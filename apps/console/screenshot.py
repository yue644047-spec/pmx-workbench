# -*- coding: utf-8 -*-
"""控制台截图脚本：起页面、等数据、截图。

用法（先起 API 与 vite dev）：
    .venv\\Scripts\\python.exe apps/console/screenshot.py <输出文件> [宽] [高]
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:5173"
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/前端截图/screen1.png")
TAB = sys.argv[4] if len(sys.argv) > 4 else ""     # 第 4 个参数：页签文字（可选）
WIDTH = int(sys.argv[2]) if len(sys.argv) > 2 else 1440
HEIGHT = int(sys.argv[3]) if len(sys.argv) > 3 else 1100


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT},
                                device_scale_factor=2)
        errors = []
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.goto(URL, wait_until="networkidle", timeout=60000)
        if TAB:
            page.get_by_role("button", name=TAB).click()
            page.wait_for_timeout(1500)          # 等第二屏取数完成
        page.wait_for_timeout(1200)
        page.screenshot(path=str(OUT), full_page=True)
        browser.close()
    print(f"截图：{OUT}")
    if errors:
        print("控制台错误：")
        for item in errors[:8]:
            print("  -", item[:200])
    else:
        print("控制台无错误")


if __name__ == "__main__":
    main()
