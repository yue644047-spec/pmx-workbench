# -*- coding: utf-8 -*-
"""前端端到端冒烟：真起服务、真开浏览器，跑用户最常走的那几步。

为什么不用 mock：界面上大多数问题（空白页、403 刷屏、入口被权限过滤掉、按钮不可点）
只有真跑起来才会暴露；契约测试永远看不见。

跳过条件：没装 playwright / 没下载 chromium 的机器自动跳过，
不让没有浏览器的环境因为这条变红（但要能一眼看出被跳过）。
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api", reason="未安装 playwright")
sync_playwright = playwright.sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CONSOLE = ROOT / "apps" / "console" / "dist" / "index.html"

# CI 上不允许静默跳过：缺浏览器/缺构建就是门禁失败，而不是"这条先不算"
REQUIRE = os.getenv("PMX_REQUIRE_E2E") == "1"


def _unavailable(reason: str):
    """缺条件时的处理：本机跳过，CI 直接失败。"""
    if REQUIRE:
        pytest.fail(f"端到端冒烟不能跳过：{reason}", pytrace=False)
    pytest.skip(reason)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _wait_ready(url: str, timeout: float = 40.0) -> bool:
    import urllib.error
    import urllib.request

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.4)
    return False


@pytest.fixture(scope="module")
def served_app(tmp_path_factory):
    """起一个真实服务（单人模式），跑完关掉。

    用**独立临时库**而不是开发库：早先直接吃 `.data/pmx-dev.db`，
    跑全量测试时它和别的用例共用，偶尔撞锁或读到上一轮残留，
    表现成「单独跑绿、一起跑红」的假抖动。
    """
    if not CONSOLE.exists():
        _unavailable("前端未构建：先跑 npx vite build")
    database = tmp_path_factory.mktemp("e2e") / "e2e.db"
    port = _free_port()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PMX_SOLO_MODE"] = "1"
    env["PMX_DB_URL"] = f"sqlite+pysqlite:///{database}"
    seeded = subprocess.run([sys.executable, "-m", "pmx.bootstrap"], cwd=str(ROOT),
                            env=env, capture_output=True, text=True)
    if seeded.returncode != 0:
        _unavailable(f"种子数据失败：{seeded.stderr[-400:]}")
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "pmx.api.app:app", "--port", str(port),
         "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    try:
        if not _wait_ready(url + "/readyz"):
            _unavailable("服务未能启动（可能是端口或数据库问题）")
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.fixture(scope="module")
def browser():
    try:
        with sync_playwright() as pw:
            instance = pw.chromium.launch()
            yield instance
            instance.close()
    except Exception as exc:                       # noqa: BLE001 浏览器缺失就跳过
        _unavailable(f"Chromium 不可用：{exc}")


def _login(page, url: str) -> list[str]:
    """登录并收集**应用自身**的错误。

    只收同源请求失败与 JS 报错：Carbon 的字体从 IBM CDN 取，
    外网一慢就会报一堆 net::ERR_CONNECTION_TIMED_OUT，那是环境问题，
    不该把门禁刷红（也不该被忽略——所以单独按来源过滤，而不是一律不记）。
    """
    errors: list[str] = []
    page.on("console", lambda message: errors.append(message.text)
            if message.type == "error" and not message.text.startswith("Failed to load resource")
            else None)
    page.on("requestfailed", lambda request: errors.append(
        f"{request.method} {request.url} {request.failure}")
        if request.url.startswith(url) else None)
    page.goto(url + "/", wait_until="networkidle", timeout=60000)
    page.wait_for_timeout(800)
    if "先告诉我你是谁" in page.inner_text("body"):
        page.get_by_role("button", name="系统管理员").first.click()
        page.get_by_role("button", name="以这个身份进入").click()
        page.wait_for_timeout(2500)
    return errors


def test_登录后能看到工作台骨架(served_app, browser):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    body = page.inner_text("body")
    assert "定量药理学工作台" in body
    # 用 data-testid 定位，不靠中文标签：改措辞不该让冒烟测试变红（P0-1）
    assert page.locator('[data-testid="composer-input"]').count() == 1, "底部对话输入缺失"
    for key in ("datasets", "runs", "report"):
        assert page.locator(f'[data-testid="tree-{key}"]').count() == 1, f"左栏缺少 {key}"
    page.close()


def _create_project(page, code: str) -> None:
    """在页面里用已登录的令牌建一个项目，然后刷新让概览选中它。"""
    result = page.evaluate(
        """async (code) => {
            const res = await fetch('/api/v1/prj/projects', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({code, name: code + ' 冒烟项目',
                    indication: '示例适应症',
                    region: 'NMPA', data_class: '受控', owner_id: 'admin',
                    compliance_owner_id: 'compliance.officer'}),
            });
            return {status: res.status, text: await res.text()};
        }""", code)
    assert result["status"] in (200, 201), f"建项目失败：HTTP {result['status']} {result['text'][:300]}"
    page.reload(wait_until="networkidle")
    page.wait_for_timeout(1500)


def test_没有项目时给出下一步而不是无限转圈(served_app, browser):
    """没有项目时，需要项目的屏必须说清「先选项目」，不能一直显示"读取中"。

    必须排在所有建项目的用例之前：它们共用一个临时库。
    """
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    page.locator('[data-testid="tree-datasets"]').click()
    page.wait_for_timeout(1500)
    assert page.locator('[data-testid="project-required"]').count() == 1
    assert "先选一个项目" in page.inner_text("body")
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_导入映射页能取到候选(served_app, browser):
    """真实数据列名不会刚好叫 TIME/CONC：映射屏要给出候选与依据，缺候选的标明需人工指定。

    完整链路（起草 → 复核 → 生效 → 预览）由 tests/test_mapping_api.py 覆盖；
    这里只验屏幕能用、候选真的来自后端，不重复造一遍状态机。
    """
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-MAP")
    page.locator('[data-testid="tree-mapping"]').click()
    page.wait_for_timeout(1500)
    page.locator('[data-testid="mapping-suggest"]').click()
    page.wait_for_timeout(1500)
    assert page.locator('[data-testid="mapping-rules"]').count() == 1, "没有出现映射规则表"
    body = page.inner_text('[data-testid="mapping-rules"]')
    assert "给药途径" in body, "样本里的列没有被识别出来"
    assert "依据" in body
    # 候选命中的列要真的带出目标变量；没命中的列必须说明需人工指定，而不是瞎填一个
    assert "EXROUTE" in body
    assert "未命中目录" in body
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_运行列表页能打开(served_app, browser):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-RUN")
    page.locator('[data-testid="tree-runs"]').click()
    page.wait_for_timeout(2000)
    body = page.inner_text("body")
    assert "运行" in body
    # 没有运行记录时必须是"说明怎么产生第一次运行"，而不是空白
    assert ("还没有运行记录" in body) or ("诊断" in body)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_质量门页列出八道门与状态(served_app, browser):
    """看不见的门会被忘掉：八道门必须全部列出来，未开始的也要在。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-GATES")
    page.locator('[data-testid="tree-gates"]').click()
    page.wait_for_timeout(1500)
    table = page.locator('[data-testid="gate-overview"]')
    assert table.count() == 1, "质量门表没渲染出来"
    body = table.inner_text()
    for gate in ("QG0", "QG2", "QG5", "QG7"):
        assert gate in body, f"缺少 {gate}"
    assert "未开始" in body
    assert "已放行 0 / 8" in page.inner_text('[data-testid="gate-summary"]')
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_模型库页能打开(served_app, browser):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-MODEL")
    page.locator('[data-testid="tree-models"]').click()
    page.wait_for_timeout(2000)
    body = page.inner_text("body")
    assert "模型库" in body
    assert ("控制流" in body) or ("还没有模型" in body)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_识别复核页有空态说明(served_app, browser):
    """没有待复核任务时要说清任务从哪来，而不是给一张空表。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-OCR")
    page.locator('[data-testid="tree-ocr"]').click()
    page.wait_for_timeout(1500)
    body = page.inner_text("body")
    assert "识别复核" in body
    assert "还没有待复核任务" in body
    assert "积压阈值" in page.inner_text('[data-testid="ocr-backlog"]')
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_导出数据页有空态与台账入口(served_app, browser):
    """导出屏：没有可导出的数据集时要说清楚，而不是给一个空表。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-EXP")
    page.locator('[data-testid="tree-export"]').click()
    page.wait_for_timeout(1500)
    assert page.locator('[data-testid="export-form"]').count() == 1, "缺少导出表单"
    body = page.inner_text("body")
    assert "用途" in body
    # 新项目没有导出记录：应当给空态说明，而不是空白
    assert ("还没有导出记录" in body) or ("没有可导出的数据集" in body)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_用户与角色页能看到名单与矩阵警告(served_app, browser):
    """合规第一问是「现在谁能干什么」：名单与权限矩阵都要在界面上看得到。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    page.locator('[data-testid="tree-users"]').click()
    page.wait_for_timeout(2000)
    assert page.locator('[data-testid="users-table"]').count() == 1, "用户名单没渲染出来"
    body = page.inner_text('[data-testid="users-table"]')
    assert "admin" in body
    assert "系统管理员" in body
    assert page.locator('[data-testid="user-role-grant"]').count() == 1, "缺少角色分配区"
    warning = page.inner_text('[data-testid="matrix-warning"]')
    assert "整体替换" in warning, "矩阵的替换语义必须在界面上说清"
    assert page.locator('[data-testid="matrix-entries"]').count() == 1
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_审计页能看到链校验结果与记录(served_app, browser):
    """审计屏必须把「哈希链是否完整」摆在记录上面，而不是只给一张表。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    page.locator('[data-testid="tree-audit"]').click()
    page.wait_for_timeout(2500)
    status = page.locator('[data-testid="audit-chain-status"]')
    assert status.count() == 1, "审计页缺少链校验状态"
    assert "哈希链" in status.inner_text()
    assert page.locator('[data-testid="audit-table"]').count() == 1, "审计记录表没渲染出来"
    assert page.locator('[data-testid="audit-export"]').count() == 1, "缺少导出入口"
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()
