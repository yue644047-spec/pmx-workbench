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
def served_app():
    """起一个真实服务（单人模式），跑完关掉。"""
    if not CONSOLE.exists():
        _unavailable("前端未构建：先跑 npx vite build")
    port = _free_port()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PMX_SOLO_MODE"] = "1"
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
    errors: list[str] = []
    page.on("console", lambda message: errors.append(message.text)
            if message.type == "error" else None)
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


def test_运行列表页能打开(served_app, browser):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    page.locator('[data-testid="tree-runs"]').click()
    page.wait_for_timeout(2000)
    body = page.inner_text("body")
    assert "运行" in body
    # 没有运行记录时必须是"说明怎么产生第一次运行"，而不是空白
    assert ("还没有运行记录" in body) or ("诊断" in body)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()


def test_模型库页能打开(served_app, browser):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = _login(page, served_app)
    page.locator('[data-testid="tree-models"]').click()
    page.wait_for_timeout(2000)
    body = page.inner_text("body")
    assert "模型库" in body
    assert ("控制流" in body) or ("还没有模型" in body)
    assert not errors, f"控制台出现错误：{errors[:3]}"
    page.close()
