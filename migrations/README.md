# 数据库迁移（alembic）

生产升级的唯一路径。`create_all` 只用于 DEV 首次建表，它不会也不能改动已有表。

## 常见操作

```bash
# 升到最新（用 PMX_DB_URL，或 -x url=... 临时指定）
.venv/Scripts/python.exe -m alembic upgrade head

# 看一下当前版本
.venv/Scripts/python.exe -m alembic current

# 改了模型之后生成迁移
.venv/Scripts/python.exe -m alembic revision --autogenerate -m "说明这次改了什么"

# 回退一步
.venv/Scripts/python.exe -m alembic downgrade -1
```

## 约定

- **URL 只有一处来源**：`-x url=` > `PMX_DB_URL` > `pmx.config.Settings`。
  `alembic.ini` 里刻意不写 URL。
- **模型清单只有一处来源**：`pmx.db.load_all_models()`；新增域模型时在那里登记，
  否则 `--autogenerate` 会漏表。
- autogenerate 的结果**必须人工看一遍**：它会把重命名当成删除+新建，
  这种迁移会丢数据。
- 初始版本 `0001` 是从当前模型全量生成的，等价于在空库上 `create_all`；
  `tests/test_migrations.py` 会验证这一点。
