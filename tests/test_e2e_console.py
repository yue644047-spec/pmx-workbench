# -*- coding: utf-8 -*-
"""前端端到端冒烟：真起服务、真开浏览器，跑用户最常走的那几步。

为什么不用 mock：界面上大多数问题（空白页、403 刷屏、入口被权限过滤掉、按钮不可点）
只有真跑起来才会暴露；契约测试永远看不见。

跳过条件：没装 playwright / 没下载 chromium 的机器自动跳过，
不让没有浏览器的环境因为这条变红（但要能一眼看出被跳过）。
"""

from __future__ import annotations

import json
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

# 服务用独立临时库，测试里要往同一个库里塞一条运行记录才能验取消/重跑。
E2E_DATABASE: Path | None = None

# CI 上不允许静默跳过：缺浏览器/缺构建就是门禁失败，而不是"这条先不算"
REQUIRE = os.getenv("PMX_REQUIRE_E2E") == "1"

# 打标记：需要浏览器，可以单独跑（pytest -m e2e）；默认仍随全量门禁跑，
# 由 pyproject 里的单条超时兜住偶发卡住（2026-10-25）。
pytestmark = pytest.mark.e2e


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
    global E2E_DATABASE
    E2E_DATABASE = database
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


def _create_project(page, code: str) -> str:
    """在页面里用已登录的令牌建一个项目，然后刷新让概览选中它。

    返回项目 ID：调用方不必再靠「概览默认选中哪个」去猜——
    全量跑时库里有多个项目，猜错就会把数据建到别的项目里。
    """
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
    return json.loads(result["text"])["data"]["project_id"]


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

    # 例行校验：点一次要真的留下记录，而不是只弹一句提示
    assert page.locator('[data-testid="audit-verify"]').count() == 1, "缺少立即校验入口"
    page.locator('[data-testid="audit-verify"]').click()
    page.wait_for_selector('[data-testid="audit-check-latest"]', timeout=15000)
    assert "校验完成" in page.inner_text('[data-testid="audit-check-latest"]')
    assert page.locator('[data-testid="audit-checks"] tbody tr').count() >= 1, "校验历史没出现"
    page.screenshot(path=str(ROOT / "docs" / "前端截图" / "audit.png"), full_page=True)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_项目成员与配额页能看成员与配额(served_app, browser):
    """项目是第一层对象：成员、配额、状态必须在一屏里看得到，而且能加人。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-PRJ")
    # 概览默认选中哪个项目不归本用例管：按名字点左栏，确保看的是刚建的项目
    page.locator(".pmx-ws__node", has_text="P-E2E-PRJ 冒烟项目").first.click()
    page.wait_for_timeout(1500)
    page.locator('[data-testid="tree-project"]').click()
    page.wait_for_timeout(2000)

    section = page.locator('[data-testid="project-admin"]')
    assert section.count() == 1, "项目成员与配额页没渲染"
    assert "P-E2E-PRJ" in section.inner_text()
    assert page.locator('[data-testid="project-members"]').count() == 1
    assert page.locator('[data-testid="project-member-add"]').count() == 1
    assert page.locator('[data-testid="project-quota"]').count() == 1

    # 真加一个人：候选来自服务端在岗名单，不是前端硬编码
    # 用 admin（系统管理员不参与签署链，不会与默认角色「建模科学家」撞互斥）
    assert _select_option_by_id(page, "member-user", "admin"), "候选成员下拉里没有人"
    page.locator('[data-testid="project-member-submit"]').click()
    page.wait_for_timeout(2000)
    assert "admin" in page.inner_text('[data-testid="project-members"]')
    page.screenshot(path=str(ROOT / "docs" / "前端截图" / "project.png"), full_page=True)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def _seed_reviewers(url: str) -> None:
    """建两个有 QG5 放行权限的真实用户（审阅人）：签署人不能再是自由文本。"""
    import json as json_module
    import urllib.error
    import urllib.request

    def post(path: str, body: dict) -> None:
        request = urllib.request.Request(
            url + path, data=json_module.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-User-Id": "admin"})
        try:
            urllib.request.urlopen(request, timeout=15).read()
        except urllib.error.HTTPError as exc:      # 已存在/已授权都不算失败
            if exc.code not in (201, 409): raise

    for user_id in ("u-reviewer", "u-approver"):
        post("/api/v1/gov/users", {"user_id": user_id, "display_name": user_id})
        post(f"/api/v1/gov/users/{user_id}/roles", {"role": "审阅人", "scope": "global"})


def _seed_queued_run(project_id: str, task_id: str) -> None:
    """往服务那个临时库里塞一条排队中的运行（取消/重跑需要有东西可点）。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from pmx.run.models import RunTask

    assert E2E_DATABASE is not None, "服务还没起来"
    engine = create_engine(f"sqlite+pysqlite:///{E2E_DATABASE}", future=True)
    try:
        with Session(engine) as session:
            session.add(RunTask(id=task_id, project_id=project_id, task_type="NCA",
                                engine_code="NCA", engine_version="1.0.0",
                                dataset_code="DS-E2E", dataset_version=1, params={},
                                priority="生产", status="排队中",
                                fingerprint=f"fp-{task_id}", submitted_by="admin"))
            session.commit()
    finally:
        engine.dispose()


def test_报告屏能起草模板并看到版本(served_app, browser):
    """报告模板是版本化对象：界面要能起草，并把版本与状态显示出来。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-TPL")
    page.locator(".pmx-ws__node", has_text="P-E2E-TPL 冒烟项目").first.click()
    page.wait_for_timeout(1500)
    page.locator('[data-testid="tree-report"]').click()
    page.wait_for_timeout(2500)

    assert page.locator('[data-testid="template-draft"]').count() == 1, "模板起草入口缺失"
    page.locator('[data-testid="template-draft-submit"]').click()
    page.wait_for_timeout(2500)

    table = page.locator('[data-testid="template-list"]')
    assert table.count() == 1, "模板列表没渲染"
    body = table.inner_text()
    assert "PMX-REPORT" in body and "v1" in body and "草稿" in body
    # 还没有报告时也要能进模板区，而不是整屏空白
    assert "还没有报告" in page.inner_text("body")
    page.screenshot(path=str(ROOT / "docs" / "前端截图" / "report.png"), full_page=True)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_通知中心能看到通道状态与空态(served_app, browser):
    """通知屏要如实说明「通道没配」，而不是列一张假送达的表。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-NTF")
    page.locator(".pmx-ws__node", has_text="P-E2E-NTF 冒烟项目").first.click()
    page.wait_for_timeout(1500)
    page.locator('[data-testid="tree-notifications"]').click()
    page.wait_for_timeout(2000)

    assert page.locator('[data-testid="notification-center"]').count() == 1, "通知屏没渲染"
    summary = page.inner_text('[data-testid="notification-summary"]')
    assert "排队超时" in summary and "投递失败" in summary
    assert "平台审计告警" in summary
    assert "外部通知通道未配置" in page.inner_text("body")
    assert "还没有通知" in page.inner_text("body")
    page.screenshot(path=str(ROOT / "docs" / "前端截图" / "notifications.png"), full_page=True)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_模型比较能并列参数差异(served_app, browser):
    """模型比较只并列事实：参数差异要标出来，拟合统计没有就说没有。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    project_id = _create_project(page, "P-E2E-CMP")
    page.locator(".pmx-ws__node", has_text="P-E2E-CMP 冒烟项目").first.click()
    # 概览是异步重取的：等顶栏真的切到这个项目，再点比较屏
    page.wait_for_function(
        """() => {
            const el = document.querySelector('.pmx-topbar__title');
            return !!el && el.textContent.includes('P-E2E-CMP');
        }""", timeout=15000)

    made = page.evaluate(
        """async (projectId) => {
            const make = async (code, cl) => fetch('/api/v1/mod/models', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({project_id: projectId, code, name: code,
                    structure: {compartments: '一室', absorption: '静脉推注'},
                    params: {CL: cl, V: 10.0}}),
            }).then((res) => res.status);
            return [await make('M-CMP-1', 1.5), await make('M-CMP-2', 1.8)];
        }""", project_id)
    assert made == [201, 201], f"建模型失败：{made}"

    fitted = page.evaluate(
        """async (projectId) => {
            const record = async (model, ofv) => fetch('/api/v1/mod/fits', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({project_id: projectId, model, ofv,
                    n_params: 3, n_obs: 40, method: 'FO', engine_ref: 'nlme@1.0.0',
                    converged: true}),
            }).then((res) => res.status);
            return [await record('M-CMP-1@1', 120.0), await record('M-CMP-2@1', 118.5)];
        }""", project_id)
    assert fitted == [201, 201], f"登记拟合结果失败：{fitted}"

    page.locator('[data-testid="tree-compare"]').click()
    page.wait_for_selector('[data-testid="model-compare-list"] tbody tr', timeout=15000)
    rows = page.locator('[data-testid="model-compare-list"] tbody tr')
    assert rows.count() == 2, "模型列表没有加载出来"
    box = page.locator('[data-testid="model-compare-list"] input[type="checkbox"]')
    box.nth(0).check()
    box.nth(1).check()
    page.locator('[data-testid="model-compare-submit"]').click()
    page.wait_for_selector('[data-testid="model-compare-result"]', timeout=15000)

    result = page.locator('[data-testid="model-compare-result"]')
    assert result.count() == 1, "比较结果没渲染"
    text = result.inner_text()
    assert "M-CMP-1@1" in text and "M-CMP-2@1" in text
    params = page.inner_text('[data-testid="compare-params"]')
    assert "CL" in params and "不同" in params
    # 拟合统计真的并列出来，并给出 ΔOFV；不是只有一句"没有数据"
    fits = page.inner_text('[data-testid="compare-fits"]')
    assert "120" in fits and "118.5" in fits and "nlme@1.0.0" in fits
    assert "-1.5" in page.inner_text('[data-testid="compare-delta"]')
    assert "ΔOFV" in page.inner_text('[data-testid="compare-fit-note"]')
    assert page.locator('[data-testid="fit-record"]').count() == 1, "缺少拟合结果登记入口"
    page.screenshot(path=str(ROOT / "docs" / "前端截图" / "model-compare.png"), full_page=True)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def _seed_parameter_estimate() -> None:
    """塞一条「已验证引擎支撑」的参数估计，供参数库屏与初值确认流程用。"""
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    from pmx.mod.library import ParameterEstimate
    from pmx.run.models import Engine

    assert E2E_DATABASE is not None, "服务还没起来"
    engine = create_engine(f"sqlite+pysqlite:///{E2E_DATABASE}", future=True)
    try:
        with Session(engine) as session:
            existing = session.execute(select(Engine).where(
                Engine.engine_code == "NCA", Engine.version == "1.0.0")).scalar_one_or_none()
            if existing is None:
                session.add(Engine(engine_code="NCA", version="1.0.0",
                                   capability={"task": ["NCA"]},
                                   io_contract={"input": "csv", "output": "json"},
                                   resource_profile={"cpu": 1}, verified=True,
                                   verification_report="QVR-E2E", registered_by="admin"))
            if session.get(ParameterEstimate, "par-e2e") is None:
                session.add(ParameterEstimate(
                    id="par-e2e", drug="万古霉素", population="患者", route="静脉",
                    dose_range="1–2 g", structure="一室",
                    params={"CL": 4.1, "V": 38.0}, source_model_ref="model-vanc-1",
                    verification_ref="NCA@1.0.0", entered_by="admin"))
            session.commit()
    finally:
        engine.dispose()


def _select_option_by_id(page, element_id: str, label_prefix: str) -> bool:
    """Carbon 的 Select 不一定把 id 放在原生 select 上，所以先按 id 找、再兜底遍历。"""
    return page.evaluate(
        """([id, prefix]) => {
            const candidates = [document.getElementById(id),
                                ...document.querySelectorAll('select')];
            for (const select of candidates) {
                if (!select || !select.options) continue;
                const option = [...select.options].find((item) => item.text.startsWith(prefix));
                if (!option) continue;
                select.value = option.value;
                select.dispatchEvent(new Event('change', { bubbles: true }));
                return true;
            }
            return false;
        }""", [element_id, label_prefix])


def test_运行页能取消并留下原因与日志(served_app, browser):
    """取消不是点一下就完：必须填原因，取消后列表与日志都要能看到。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-CANCEL")
    # 全量跑时模块库里已经有好几个项目，界面默认选哪一个不归本用例管。
    # 所以不猜：问接口「现在选中的是哪个项目」，把运行塞进那一个。
    selected = page.evaluate(
        """async () => {
            const res = await fetch('/api/v1/console/overview');
            const body = await res.json();
            return (body.data && body.data.project) || '';
        }""")
    assert selected, "概览没有选中任何项目"
    _seed_queued_run(selected, "task-e2e-cancel")
    # 不刷新：刷新会让概览重新挑项目，而运行页每次进入都会重新取数。
    page.locator('[data-testid="tree-runs"]').click()
    page.wait_for_timeout(2000)

    assert page.locator('[data-testid="run-list"]').count() == 1, "运行列表没渲染"
    assert "排队中" in page.inner_text('[data-testid="run-list"]')

    page.locator('[data-testid="run-cancel"]').click()
    page.wait_for_timeout(500)
    # 不填原因时确认按钮应不可点：这是审计要求，不是可选项
    assert page.locator('[data-testid="run-cancel-confirm"]').is_disabled()
    page.locator('[data-testid="run-cancel-reason"]').fill("参数导错，重来")
    page.locator('[data-testid="run-cancel-confirm"]').click()
    page.wait_for_timeout(2500)

    body = page.inner_text("body")
    assert "已取消" in body
    assert "参数导错，重来" in body
    log_rows = page.locator('[data-testid="run-log"] tbody tr')
    assert log_rows.count() >= 1, "取消后没有日志事件"
    assert "取消" in log_rows.first.inner_text()
    page.screenshot(path=str(ROOT / "docs" / "前端截图" / "run-control.png"), full_page=True)

    # 取消后重跑入口必须出现。不在这里真点：重跑要求原数据集仍过 QG2，
    # 这里只塞了一条运行记录，没有配套的锁库数据集——点了必然被服务端拒。
    # 重跑的真正语义（新尝试、序号递增、原记录不动）由 tests/test_run_control.py 覆盖。
    assert page.locator('[data-testid="run-retry"]').count() == 1, "已取消的运行没有重跑入口"
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()

def test_参数库能看验证状态并走完确认流程(served_app, browser):
    """参数库不是一张只读表：验证是否仍有效、跨人群警告、初值确认都必须能在界面上看到。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _seed_parameter_estimate()
    page.locator('[data-testid="tree-params"]').click()
    page.wait_for_timeout(2000)

    table = page.locator('[data-testid="params-list"]')
    assert table.count() == 1, "参数库列表没渲染出来"
    body = table.inner_text()
    assert "万古霉素" in body
    assert "已验证" in body, "没有显示当前验证状态"
    assert "model-vanc-1" in body

    # 目标人群切成儿童：跨人群套用必须出现警告，而不是让人自己去猜
    assert _select_option_by_id(page, "filter-target", "儿童"), "找不到目标人群下拉"
    page.wait_for_timeout(1500)
    assert page.locator(".pmx-warn").count() >= 1, "跨人群套用没有给警告"
    assert "跨人群" in page.inner_text("body")

    # 血缘：能追到来源模型与验证记录，并标明验证是否仍有效
    page.get_by_role("button", name="看血缘").first.click()
    page.wait_for_timeout(1500)
    lineage = page.inner_text('[data-testid="param-lineage"]')
    assert "来源模型" in lineage
    assert "验证记录" in lineage
    assert "当前有效" in lineage

    # 初值建议：未确认前「送进拟合」必须不可点
    page.locator("#sug-model").fill("model-vanc-1")
    page.locator("#sug-drug").fill("万古霉素")
    page.locator('[data-testid="suggestion-create"]').click()
    page.wait_for_timeout(2000)
    listing = page.locator('[data-testid="suggestion-list"]')
    assert listing.count() == 1, "建议列表没出现"
    assert "待人工确认" in listing.inner_text()
    apply_button = page.locator('[data-testid^="suggestion-apply-"]').first
    assert apply_button.is_disabled(), "未确认的建议竟然能直接送进拟合"
    page.locator('[data-testid^="suggestion-confirm-"]').first.click()
    page.wait_for_timeout(2000)
    assert "已确认" in page.inner_text('[data-testid="suggestion-list"]')
    assert not page.locator('[data-testid^="suggestion-apply-"]').first.is_disabled(), "确认后仍然不能送进拟合"
    page.locator('[data-testid^="suggestion-apply-"]').first.click()
    page.wait_for_timeout(2000)
    assert "已进入拟合" in page.inner_text('[data-testid="suggestion-list"]')
    page.screenshot(path=str(ROOT / "docs" / "前端截图" / "params.png"), full_page=True)

    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()

def _seed_unlocked_dataset(project_id: str, dataset_code: str = "DS-E2E-LOCK") -> None:
    """塞一个未锁库的数据集版本，让锁库面板在界面上出现。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from pmx.dat.models import DatasetVersion

    assert E2E_DATABASE is not None, "服务还没起来"
    engine = create_engine(f"sqlite+pysqlite:///{E2E_DATABASE}", future=True)
    try:
        with Session(engine) as session:
            if session.get(DatasetVersion, 1) is None:
                session.add(DatasetVersion(id=1, dataset_code=dataset_code, version=1,
                                           project_id=project_id, layer="L0", domain="RAW",
                                           source_object_key="obj-e2e",
                                           source_sha256="sha-e2e",
                                           mapping_version="map-e2e",
                                           created_by="admin"))
            session.commit()
    finally:
        engine.dispose()


def test_锁库面板只让当前身份签自己的角色(served_app, browser):
    """P0 回归：界面不能再出现「复核人 / 批准人账号」这种替别人签的输入框。"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    selected = page.evaluate(
        """async () => {
            const res = await fetch('/api/v1/console/overview');
            const body = await res.json();
            return (body.data && body.data.project) || '';
        }""")
    if not selected:
        _create_project(page, "P-E2E-LOCK")
        selected = page.evaluate(
            """async () => {
                const res = await fetch('/api/v1/console/overview');
                const body = await res.json();
                return (body.data && body.data.project) || '';
            }""")
    assert selected, "没有可用的项目"
    _seed_unlocked_dataset(selected)
    page.locator('[data-testid="tree-datasets"]').click()
    page.wait_for_timeout(2500)
    page.get_by_role("button").filter(has_text="DS-E2E-LOCK").first.click()
    page.wait_for_timeout(2000)

    body = page.inner_text("body")
    assert "锁库双签：DS-E2E-LOCK@1" in body
    assert "签名人固定为" in body, "没有说明签名人就是当前身份"
    assert page.locator("#lock-reviewer").count() == 0, "还在让人填别人的账号"
    assert page.locator("#lock-approver").count() == 0
    assert page.locator("#lock-role").count() == 1, "缺少角色选择"
    assert "待签" in body
    page.screenshot(path=str(ROOT / "docs" / "前端截图" / "lock-sign.png"), full_page=True)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()

def test_运行页能把排队任务真正执行掉(served_app, browser):
    """队列执行器接线：点一下「执行队列」，排队中的记录必须有终态与可读原因。

    这里故意不塞数据集：执行器会如实失败并写原因，正好验证
    「失败也要落库、也要在界面上看得见」，而不是永远停在排队中。
    """
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-DISPATCH")
    selected = page.evaluate(
        """async () => {
            const res = await fetch('/api/v1/console/overview');
            const body = await res.json();
            return (body.data && body.data.project) || '';
        }""")
    assert selected, "概览没有选中项目"
    _seed_queued_run(selected, "task-e2e-dispatch")
    page.locator('[data-testid="tree-runs"]').click()
    page.wait_for_timeout(2000)
    assert "排队中" in page.inner_text('[data-testid="run-list"]')

    page.locator('[data-testid="run-dispatch"]').click()
    page.wait_for_timeout(3000)
    listing = page.inner_text('[data-testid="run-list"]')
    assert "排队中" not in listing, "执行后仍然是排队中"
    assert "失败" in listing, "执行结果没有落到界面状态上"
    assert "失败原因" in listing, "失败没给出可读原因"
    page.screenshot(path=str(ROOT / "docs" / "前端截图" / "run-dispatch.png"), full_page=True)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()

def test_剂量方案模拟能比较两个方案并给达标概率(served_app, browser):
    """模拟屏必须跑真引擎：表格有两个方案、达标概率是数字、曲线来自返回结果。"""
    page = browser.new_page(viewport={"width": 1400, "height": 1000})
    errors = _login(page, served_app)
    _create_project(page, "P-E2E-SIM")
    page.locator('[data-testid="tree-simulate"]').click()
    page.wait_for_timeout(1500)
    assert page.locator('[data-testid="sim-empty"]').count() == 1, "初始空态没出现"
    page.fill("#sim-win-low", "1")
    page.fill("#sim-win-high", "10")
    page.select_option("#sim-compartments", "2")
    assert "二室模型" in page.inner_text("body"), "切换到二室后标题没变"

    page.locator('[data-testid="sim-run"]').click()
    page.wait_for_selector('[data-testid="sim-table"]', timeout=30000)
    rows = page.locator('[data-testid="sim-table"] tbody tr')
    assert rows.count() == 2, "两个方案没有并列展示"
    assert "窗内时间" in page.inner_text('[data-testid="sim-table"]'), "浓度窗内时间列没出现"
    assert page.locator('[data-testid="sim-chart"]').count() == 1, "曲线没画出来"
    assert page.locator('[data-testid="sim-task"]').count() == 1, "执行后没显示运行号"
    assert "运行 task-" in page.inner_text('[data-testid="sim-task"]')
    pta_text = page.locator('[data-testid="sim-pta"]').first.inner_text()
    assert pta_text.strip().endswith("%"), f"达标概率不是百分比：{pta_text}"

    # 报告不是点一下就有：QG5 未放行时必须如实说原因
    page.locator('[data-testid="sim-report"]').click()
    page.wait_for_timeout(2500)
    assert "QG5" in page.inner_text("body"), "未放行时没有给出 QG5 拦截原因"
    page.screenshot(path=str(ROOT / "docs" / "前端截图" / "simulation.png"), full_page=True)

    # 走完整条合规链：分析计划 → 开评审 → 提交结果 → 四眼放行 → 起草报告
    _seed_reviewers(served_app)
    page.locator('[data-testid="tree-runs"]').click()
    page.wait_for_timeout(2500)
    page.wait_for_selector('[data-testid="review-panel"]', timeout=20000)
    page.locator('[data-testid="review-plan"]').click()
    page.wait_for_selector('[data-testid="review-submit"]', timeout=20000)
    page.locator('[data-testid="review-submit"]').click()
    page.wait_for_selector('[data-testid="review-release"]', timeout=20000)
    page.wait_for_timeout(2500)                 # 等签署人下拉加载完，按钮才可用
    page.locator('[data-testid="review-release"]').click()
    page.wait_for_timeout(2500)
    assert "已放行" in page.inner_text('[data-testid="review-panel"]'), "四眼放行没有生效"
    page.locator('[data-testid="review-report"]').click()
    page.wait_for_timeout(3000)
    assert "rpt-" in page.inner_text("body"), "放行后没有生成报告草稿"
    page.screenshot(path=str(ROOT / "docs" / "前端截图" / "run-review.png"), full_page=True)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()
