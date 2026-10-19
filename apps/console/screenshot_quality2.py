# -*- coding: utf-8 -*-
"""第四屏复核：签署回填后应显示两条签名。"""
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path("docs/前端截图/screen4-quality-fixed.png")
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto("http://127.0.0.1:5173", wait_until="networkidle", timeout=60000)
    page.get_by_role("button", name="四眼与签署").click()
    page.wait_for_timeout(2000)
    page.get_by_role("cell", name="QG2").first.click()
    page.wait_for_timeout(800)
    page.screenshot(path=str(OUT), full_page=True)
    body = page.inner_text("body")
    print("含数据管理员:", "数据管理员" in body)
    print("含项目负责人:", "项目负责人" in body)
    print("含有效标记:", "有效" in body)
    browser.close()
print("截图:", OUT)
print("控制台错误:", errors[:2] if errors else "无")
