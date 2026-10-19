# -*- coding: utf-8 -*-
"""第五屏端到端：进入引擎目录 → 提交一次 QSP 任务 → 截结果图。"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path("docs/前端截图/screen5-engine.png")

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 1200}, device_scale_factor=2)
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto("http://127.0.0.1:5173", wait_until="networkidle", timeout=60000)
    page.get_by_role("button", name="引擎", exact=True).click()
    page.wait_for_timeout(1500)
    page.get_by_role("button", name="提交任务").click()
    page.wait_for_timeout(3000)
    page.screenshot(path=str(OUT), full_page=True)
    text = page.inner_text("body")
    for key in ("引擎目录", "qsp@1.0.0", "执行结果", "receptor_final"):
        if key in text:
            idx = text.find(key)
            print(key, "->", text[idx:idx + 90].replace("\n", " | "))
    browser.close()
print("截图:", OUT)
print("控制台错误:", errors[:2] if errors else "无")
