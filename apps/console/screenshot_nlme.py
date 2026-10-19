# -*- coding: utf-8 -*-
"""第三屏端到端：点开群体拟合 → 运行拟合 → 截结果图并打印数值。"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/前端截图/screen3-nlme-result.png")

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 1100}, device_scale_factor=2)
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto("http://127.0.0.1:5173", wait_until="networkidle", timeout=60000)
    page.get_by_role("button", name="群体拟合").click()
    page.wait_for_timeout(800)
    page.get_by_role("button", name="运行拟合").click()
    page.wait_for_timeout(4000)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT), full_page=True)
    # 抓结果区文字，用于核对（不依赖截图肉眼）
    text = page.inner_text("body")
    for key in ("拟合结果", "CL (L/h)", "OFV", "收敛"):
        idx = text.find(key)
        if idx >= 0:
            print(key, "->", text[idx:idx + 90].replace("\n", " | "))
    browser.close()
print("截图:", OUT)
print("控制台错误:", errors[:3] if errors else "无")
