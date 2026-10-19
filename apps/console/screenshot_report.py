# -*- coding: utf-8 -*-
"""报告审批屏端到端截图。"""
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path("docs/前端截图/screen6-report.png")
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 1300}, device_scale_factor=2)
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto("http://127.0.0.1:5173", wait_until="networkidle", timeout=60000)
    page.get_by_role("button", name="报告审批").click()
    page.wait_for_timeout(3000)
    page.screenshot(path=str(OUT), full_page=True)
    body = page.inner_text("body")
    for key in ("报告（", "电子签名", "已归档", "有效", "当前内容哈希"):
        if key in body:
            idx = body.find(key)
            print(key, "->", body[idx:idx + 70].replace("\n", " | "))
    print("失效出现:", "失效" in body)
    browser.close()
print("截图:", OUT)
print("控制台错误:", errors[:2] if errors else "无")
