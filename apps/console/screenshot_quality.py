# -*- coding: utf-8 -*-
"""第四屏端到端：进入「四眼与签署」并截图。"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path("docs/前端截图/screen4-quality.png")

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 1000}, device_scale_factor=2)
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto("http://127.0.0.1:5173", wait_until="networkidle", timeout=60000)
    page.get_by_role("button", name="四眼与签署").click()
    page.wait_for_timeout(2500)
    page.screenshot(path=str(OUT), full_page=True)
    text = page.inner_text("body")
    for key in ("四眼与签署", "QG2", "尚有角色未签", "签署"):
        if key in text:
            idx = text.find(key)
            print(key, "->", text[idx:idx + 100].replace("\n", " | "))
    browser.close()
print("截图:", OUT)
print("控制台错误:", errors[:2] if errors else "无")
