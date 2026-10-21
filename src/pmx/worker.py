# -*- coding: utf-8 -*-
"""常驻运行 worker：轮询队列，调度一条、执行一条，直到队列清空或进程被停。

为什么单独一个进程：API 进程不该长时间占着做数值计算；界面的「提交运行」
也就能在后台真正算完，而不是停在「运行中」永不落地。

用法：
    .venv\\Scripts\\python.exe -m pmx.worker                # 常驻，每 2 秒看一眼
    .venv\\Scripts\\python.exe -m pmx.worker --once         # 只处理一轮（测试/定时任务）
    .venv\\Scripts\\python.exe -m pmx.worker --limit 5 --interval 5
"""

from __future__ import annotations

import argparse
import time

from .db import get_engine, session_scope
from .run.executor import TaskExecutor
from .run.scheduler import Scheduler


def run_once(limit: int = 5, actor: str = "worker") -> list[str]:
    """调度并执行最多 limit 条任务，返回处理过的任务 id。"""
    with session_scope(get_engine()) as session:
        started = Scheduler(session).dispatch(actor=actor, limit=limit)
        executor = TaskExecutor(session)
        for task_id in started:
            executor.execute(task_id, actor=actor)
        return started


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="pmx 运行队列 worker")
    parser.add_argument("--once", action="store_true", help="只处理一轮")
    parser.add_argument("--limit", type=int, default=5, help="每轮最多执行几条")
    parser.add_argument("--interval", type=float, default=2.0, help="空闲轮询间隔（秒）")
    args = parser.parse_args(argv)

    if args.once:
        handled = run_once(limit=args.limit)
        print(f"本轮执行 {len(handled)} 条：{', '.join(handled) or '（队列为空）'}")
        return 0
    try:
        while True:
            handled = run_once(limit=args.limit)
            if not handled:
                time.sleep(args.interval)
    except KeyboardInterrupt:
        print("worker 已停止")
        return 0


if __name__ == "__main__":  # pragma: no cover - 进程入口
    raise SystemExit(main())
