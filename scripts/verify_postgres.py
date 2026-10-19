# -*- coding: utf-8 -*-
"""在真机 PostgreSQL 上验 RLS 与审计只追加。

用法：
    python scripts/verify_postgres.py [postgresql://pmx@127.0.0.1:55432/postgres]

URL 省略时依次取 PMX_TEST_PG_URL、PMX_DB_URL。验证会建一个临时库，跑完即删。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pmx.dbverify import PostgresVerifyError, verify  # noqa: E402


def main() -> int:
    url = (sys.argv[1] if len(sys.argv) > 1
           else os.getenv("PMX_TEST_PG_URL") or os.getenv("PMX_DB_URL", ""))
    if not url or "postgres" not in url:
        print("需要一个 PostgreSQL URL（参数或 PMX_TEST_PG_URL / PMX_DB_URL）", file=sys.stderr)
        return 2
    try:
        result = verify(url)
    except PostgresVerifyError as exc:
        print(f"验证失败：{exc}", file=sys.stderr)
        return 1
    print(f"通过：临时库 {result['database']} 上执行 {len(result['applied'])} 份脚本，"
          f"{result['checks']} 条断言全部 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
