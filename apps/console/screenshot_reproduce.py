# -*- coding: utf-8 -*-
"""论文复现屏：规则抽取 + LLM 失败提示，两张截图。"""
from pathlib import Path
from playwright.sync_api import sync_playwright

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 1200}, device_scale_factor=2)
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto("http://127.0.0.1:5173", wait_until="networkidle", timeout=60000)
    page.get_by_role("button", name="论文复现").click()
    page.wait_for_timeout(1200)
    page.get_by_role("button", name="规则抽取").click()
    page.wait_for_timeout(2500)
    page.screenshot(path="docs/前端截图/screen7-reproduce.png", full_page=True)
    body = page.inner_text("body")
    for key in ("抽取结果", "缺失", "冲突", "报告指标"):
        if key in body:
            idx = body.find(key)
            print(key, "->", body[idx:idx + 80].replace("\n", " | "))
    # LLM 失败路径
    page.get_by_role("button", name="LLM 增强抽取").click()
    page.wait_for_timeout(3000)
    page.screenshot(path="docs/前端截图/screen7-reproduce-llm-fail.png", full_page=True)
    body2 = page.inner_text("body")
    print("LLM 失败提示出现:", "LLM 增强抽取失败" in body2)
    browser.close()
print("截图完成")
print("控制台错误:", errors[:2] if errors else "无")
