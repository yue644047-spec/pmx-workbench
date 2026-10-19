# -*- coding: utf-8 -*-
"""生成 PostgreSQL 落地脚本：python infra/db/gen_schema.py [输出目录]"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from pmx.dbgen import main  # noqa: E402

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
