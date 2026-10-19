# -*- coding: utf-8 -*-
"""Windows 单文件版入口：起服务 → 挑空闲端口 → 打开浏览器。

打包后用 PyInstaller 运行；源码方式也可直接用 `python scripts/windows_entry.py` 验证行为一致。
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

HOST = "127.0.0.1"


def _console_dir() -> Path:
    """定位前端产物。

    候选顺序与后端 `pmx.api.app` 保持一致，否则会出现「后端能出界面、入口脚本说没产物」的矛盾：
      1) 包内 pmx/_console（打包时随包收集，最稳）
      2) _MEIPASS/apps/console/dist
      3) 仓库 apps/console/dist（源码运行）
    """
    bundled = getattr(sys, "_MEIPASS", None)
    candidates = []
    if bundled:
        candidates += [Path(bundled) / "pmx" / "_console",
                        Path(bundled) / "apps" / "console" / "dist"]
    candidates.append(Path(__file__).resolve().parents[1] / "apps" / "console" / "dist")
    return next((c for c in candidates if (c / "index.html").exists()), candidates[-1])


def _free_port(start: int = 8010) -> int:
    for port in range(start, start + 200):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((HOST, port))
            except OSError:
                continue
            return port
    raise RuntimeError("找不到可用端口（8010-8209 全被占用）")


def _open_browser_when_ready(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((HOST, int(url.rsplit(":", 1)[1].strip("/"))), timeout=0.5):
                webbrowser.open(url)
                return
        except OSError:
            time.sleep(0.3)


def main() -> int:
    # 个人使用默认开单人模式：一个人也能锁库做事；想走双签就设 PMX_SOLO_MODE=0
    os.environ.setdefault("PMX_SOLO_MODE", "1")
    console = _console_dir()
    if not (console / "index.html").exists():
        print("前端产物缺失：apps/console/dist/index.html 不存在。", file=sys.stderr)
        print("请在 apps/console 下执行 npx vite build 后重试。", file=sys.stderr)
        return 2

    port = _free_port()
    url = f"http://{HOST}:{port}/"
    print(f"定量药理学工作台已启动：{url}")
    print("关闭此窗口即停止服务（Ctrl+C）。")
    threading.Thread(target=_open_browser_when_ready, args=(url,), daemon=True).start()

    import uvicorn

    from pmx.api.app import create_app

    uvicorn.run(create_app(), host=HOST, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
