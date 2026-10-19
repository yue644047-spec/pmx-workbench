# -*- coding: utf-8 -*-
"""写流程端到端：上传 → 登记 → 质检，走界面并截图。"""
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path("docs/前端截图/screen2-import.png")
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 1200}, device_scale_factor=2)
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto("http://127.0.0.1:5173", wait_until="networkidle", timeout=60000)
    page.get_by_role("button", name="数据集与血缘").click()
    page.wait_for_timeout(2000)
    page.get_by_label("数据集代码").fill("DS-UI-FLOW2")
    page.get_by_role("button", name="上传并校验").click()
    page.wait_for_timeout(6000)
    page.screenshot(path=str(OUT), full_page=True)
    body = page.inner_text("body")
    for key in ("导入成功", "已登记", "质量校验", "流程被拒"):
        if key in body:
            idx = body.find(key)
            print(key, "->", body[idx:idx + 80].replace("\n", " | "))
    print("被拒:", "流程被拒" in body)
    browser.close()
print("截图:", OUT)
print("控制台错误:", errors[:2] if errors else "无")
