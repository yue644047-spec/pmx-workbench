# -*- coding: utf-8 -*-
"""写操作端到端：在界面上把 DS-LOCK-DEMO@1 锁库并双签，然后截图。"""
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path("docs/前端截图/screen2-lock.png")
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 1100}, device_scale_factor=2)
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto("http://127.0.0.1:5173", wait_until="networkidle", timeout=60000)
    page.get_by_role("button", name="数据集与血缘").click()
    page.wait_for_timeout(2000)
    # 选未锁库的数据集
    page.get_by_role("button", name="DS-LOCK-DEMO@1 · L0 · 未锁库").click()
    page.wait_for_timeout(1200)
    page.screenshot(path=str(OUT.with_name("screen2-lock-before.png")), full_page=True)
    page.get_by_role("button", name="锁库并双签").click()
    page.wait_for_timeout(3000)
    page.screenshot(path=str(OUT), full_page=True)
    body = page.inner_text("body")
    print("出现成功提示:", "已锁库" in body)
    print("出现拒绝提示:", "锁库被拒" in body)
    browser.close()
print("截图:", OUT)
print("控制台错误:", errors[:2] if errors else "无")
