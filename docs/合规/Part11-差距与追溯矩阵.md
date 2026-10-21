# 21 CFR Part 11 差距与追溯矩阵

> 文档性质：**系统自评**，不是合规结论，也不构成法律意见。
> 目的：把现有能力逐条对到 Part 11 要求，写清证据、差距与责任方，
> 让机构在做验证与递交决策时有一份可核对的底稿。
>
> 适用范围：本仓库当前版本（`pmx-workbench`），部署形态为机构内网单机/单服务。
> 口径：只有**已在代码或文档中落地、且有可复现证据**的条目才标「已具备」；
> 需要机构制度、培训或外部环境才能闭环的，标「组织责任」或「未具备」。

---

## 1. 结论摘要

| 符合度 | 条目数 | 说明 |
| --- | --- | --- |
| 已具备 | 4 | 审计追踪（技术控制）、权限检查、签名与记录绑定、签到人级签名（报告与数据锁库） |
| 部分具备 | 9 | 验证、准确副本、记录保护、访问控制、操作检查、输入检查、签名表现、身份唯一性、口令控制 |
| 未具备 | 1 | 文档受控管理 |
| 组织责任 | 2 | 培训与资质、责任签署制度 |
| 不适用 | 1 | 开放系统（当前为封闭系统；如开放远程访问则重新评估） |

**最影响「能否用于受监管场景」的两件事**（按风险排序）：

1. **留存、法律保留、备份恢复未实现**：审计与记录能查、能导出，但没有留存期限策略、
   不可删除期、备份与恢复演练（11.10(c)）。
2. **本地口令/TOTP 不是机构身份源**：没有接 SSO/IDP、TOTP 密钥以明文存库、无恢复码；
   令牌仍是内存态，重启即失效（11.300）。

---

## 2. 逐条矩阵

### 2.1 11.10 控制系统

| 条款 | 要求（摘要） | 现状 | 证据 | 差距 | 符合度 |
| --- | --- | --- | --- | --- | --- |
| 11.10(a) | 验证系统能稳定产生准确、可靠结果 | 全量自动化测试、迁移一致性检查、引擎恢复性研究（FO/NCA 等）、持续集成本地脚本 | `tests/`、`docs/STATS.md`、`docs/开发说明.md`、`infra/ci/` | 无正式验证方案（VP）、IQ/OQ/PQ 报告与签批；无真实 CI 运行记录 | 部分具备 |
| 11.10(b) | 能生成准确、完整的电子记录副本，供检查 | 审计 CSV 导出；数据集 XPT/CSV 导出并带哈希；报告归档包含取值、章节、溯源与签名摘要 | `src/pmx/api/app.py`（`/gov/audit/export`、`/dat/exports/.../download`）、`src/pmx/rep/service.py`、`src/pmx/reg/package.py` | 审计记录无人类可读 PDF/打印版；导出的完整性依赖调用方保存哈希 | 部分具备 |
| 11.10(c) | 记录保护、可检索，保存期内可读 | 审计事件禁止 ORM 修改/删除；哈希链 + 例行校验；对象存储按哈希寻址；审计可按对象/人/动作/时间检索 | `src/pmx/audit.py`、`src/pmx/gov/audit_check.py`、`src/pmx/storage.py`、`tests/test_audit_check.py`、`tests/test_audit_query.py` | **无留存期限与法律保留**；无备份/恢复；数据库管理员可重算整条链；无归档介质迁移策略 | 部分具备 |
| 11.10(d) | 限制系统访问，仅授权人员可访问 | 能力矩阵（起草→复核→生效）、项目范围角色、角色互斥、账号停用、令牌过期；**口令校验 + 失败锁定 + 首登强制改密 + TOTP 二次认证** | `src/pmx/gov/service.py`、`src/pmx/gov/passwords.py`、`src/pmx/gov/second_factor.py`、`tests/test_navigation.py`、`tests/test_auth.py`、`tests/test_totp.py` | 无 SSO/MFA 统一管理；DEV 头身份仅在 DEV/TEST 可用；令牌为内存表；无并发会话与锁定策略 | 部分具备 |
| 11.10(e) | 安全、可追溯的审计追踪 | 追加式审计：操作人、动作、对象、前后值、原因、时间、trace_id；哈希链；断链可定位并留检查记录 | `src/pmx/audit.py`、`src/pmx/gov/audit_check.py`、`docs/工作台完善点清单.md` §32–§33 | 无留存期；无外部 WORM；审计复核是人工动作，没有周期性签核流程 | 已具备（技术控制）/ 部分（制度） |
| 11.10(f) | 操作检查：顺序、有效性 | 审计序号唯一、链哈希逐条复算、导出前重算内容哈希、数据集版本与引擎版本准入 | `src/pmx/audit.py`、`src/pmx/api/app.py`、`tests/test_audit_check.py`、`tests/test_export.py` | 无系统级「操作检查规范」文档；部分检查散落在服务层 | 部分具备 |
| 11.10(g) | 权限检查：确保只有授权者可执行 | 接口层统一 `gov.check`；四眼（编制/复核/批准互斥）；项目成员校验；导航按能力位过滤 | `src/pmx/api/app.py`、`src/pmx/gov/service.py`、`tests/test_gov.py`、`tests/test_review_report.py` | 依赖身份可信；无集中式策略引擎与定期权限复核报告 | 已具备（技术控制） |
| 11.10(h) | 输入校验：设备/数据有效性 | 参数边界与结构枚举、数据集 QG2 准入、PDF/下载体积上限、日志脱敏 | `src/pmx/mod/service.py`、`src/pmx/run/service.py`、`src/pmx/ai/pdf.py`、`src/pmx/run/observability.py`、`tests/test_model.py`、`tests/test_scan.py` | 无统一的输入校验清单与边界值测试矩阵（部分验证散在用例中） | 部分具备 |
| 11.10(i) | 人员培训与资质 | 用户模型有 `qualified` 属性，可记录与展示资质状态；**未参与授权判定** | `src/pmx/gov/models.py`、`src/pmx/api/app.py` | 无培训记录、无资质到期管理；无法在系统内证明「谁受过什么培训」 | 组织责任（平台仅承载属性） |
| 11.10(j) | 责任签署制度 | 电子签名与审批意见记录在报告/门记录中 | `src/pmx/gov/quality.py`、`src/pmx/rep/service.py` | 机构需发布书面签署责任制度；系统不提供制度版本管理 | 组织责任 |
| 11.10(k) | 系统文档控制 | 仓库内有开发说明、完善点清单、STATS、用户手册类文档 | `docs/` | 文档无受控编号、审批页、发放/回收记录；无 ADR | 未具备（文档控制层面） |

### 2.2 11.50 / 11.70 签名表现与链接

| 条款 | 要求（摘要） | 现状 | 证据 | 差距 | 符合度 |
| --- | --- | --- | --- | --- | --- |
| 11.50 | 签名须显示姓名、日期时间、含义 | 报告屏展示签署人、意图、范围、时间、有效性；归档包含签名摘要 | `apps/console/src/ReportView.jsx`、`src/pmx/rep/service.py`、`tests/test_signature_validity.py` | 无打印/PDF 版签名页；归档摘要不含完整签名校验值链 | 部分具备 |
| 11.70 | 签名与记录不可分离，记录被改则签名失效 | 签名绑定 `object_version` 与内容哈希；查询时按当前内容重算；内容变更即显示失效并给原因 | `src/pmx/gov/quality.py`、`src/pmx/api/app.py`（`/signatures`）、`tests/test_signature_validity.py` | 归档后更正走新版本，但无跨版本签名谱系视图 | 已具备 |

### 2.3 11.100 / 11.200 / 11.300 电子签名

| 条款 | 要求（摘要） | 现状 | 证据 | 差距 | 符合度 |
| --- | --- | --- | --- | --- | --- |
| 11.100 | 签名唯一、身份可验证、不得重用 | `user_id` 主键唯一；账号停用；签名记录签署人；登录提供口令校验 | `src/pmx/gov/models.py`、`src/pmx/gov/quality.py`、`src/pmx/gov/passwords.py`、`tests/test_auth.py` | **无独立身份核验流程**（账号由管理员创建）；无「ID 不复用」约束校验；无签名人授权清单 | 部分具备 |
| 11.200 | 签名由两个不同组件构成；非连续访问须重新认证 | 口令（知道）+ TOTP 动态码（持有设备）；报告复核、批准拆成两步；**数据锁库改为逐人签署**（每人用自己的账号调 `lock/sign`，签名人取当前登录身份，请求体里的他人账号无效），两角色签完自动锁库；两步/两人各自要求动态码；动态码防重放 | `src/pmx/gov/second_factor.py`、`src/pmx/gov/totp.py`、`src/pmx/dat/service.py`、`src/pmx/api/app.py`、`tests/test_totp.py`、`tests/test_report_signer_auth.py`、`tests/test_lock_signers.py` | DEV 下未启用 TOTP 仍可签（演示路径，VAL/PROD 拒绝）；TOTP 失败无锁定与恢复码 | 已具备（技术控制；演示路径与组织制度另计） |
| 11.300 | 身份码/口令的发放、周期更换、保密与丢失处置 | PBKDF2-HMAC-SHA256 + 随机盐；≥12 位且至少两类字符；连续失败 5 次锁定 15 分钟；管理员重置后强制首登改密；审计不含口令；TOTP 密钥与动态码防重放 | `src/pmx/gov/auth.py`、`src/pmx/gov/passwords.py`、`src/pmx/gov/second_factor.py`、`tests/test_auth.py`、`tests/test_totp.py` | 无口令更换周期、无自助找回；令牌在内存；无并发会话上限；TOTP 失败未纳入锁定、无恢复码；TOTP 密钥明文存库 | 部分具备 |

### 2.4 11.30 开放系统

| 条款 | 现状 | 结论 |
| --- | --- | --- |
| 11.30 | 当前部署为机构内网封闭系统；如开放外网/远程访问，则适用开放系统要求（加密、访问控制、签署与记录保护） | 暂不适用；一旦开放远程访问须重新评估并补充传输加密、边界防护与审计 |

---

## 3. 高风险差距与建议处置

| 优先级 | 差距 | 影响 | 建议 |
| --- | --- | --- | --- |
| P0 | 留存期限、法律保留、备份恢复未实现 | 11.10(c) 不满足；记录可能丢失或提前删除 | 定义留存矩阵（对象/年限/介质）；实现软删除禁止与保留期锁定；建立备份与恢复演练 |
| P1 | 本地口令/TOTP 未接机构身份源 | 账号生命周期、离职回收、身份核验仍靠人工；TOTP 密钥明文存库 | 接 SSO/OIDC 或 LDAP；TOTP 密钥加密存储；增加恢复码与失败锁定 |
| P1 | 令牌为内存态、无并发会话上限 | 重启即全员掉线；无法限制共享账号 | 换签名令牌 + 持久化会话；增加并发会话与设备管理 |
| P1 | 无正式验证方案与 IQ/OQ/PQ | 11.10(a) 只能算「自动化测试」，不能算「系统验证」 | 编写 VP、需求追溯矩阵、IQ/OQ/PQ 脚本与报告模板，纳入签批 |
| P1 | 审计链可被数据库管理员重算 | 防篡改强度有限 | 导出到 WORM/只写对象存储或远程日志；定期对账 |
| P1 | 文档无受控管理 | 11.10(k) 不满足 | 文档编号、版本、审批页、发放记录；把本文件纳入受控清单 |
| P2 | 无人类可读审计报表 | 11.10(b) 检查不便 | 增加审计摘要 PDF/打印视图（不引入第三方渲染库的前提下可先做 HTML 打印） |
| P2 | 输入校验缺统一清单 | 11.10(h) 证据分散 | 建立边界值测试矩阵，按对象类型归档证据 |

**已关闭**：数据集锁库的双签人原由请求字段声明（操作者做完 TOTP 后可代填他人账号）。
2026-10-21 起改为**逐人签署**：每位签署人用自己的登录身份调用
`POST /dat/datasets/{code}/lock/sign`，签名记录只取当前身份；同一人不能签两个角色；
强制口令环境下旧的一次性接口直接拒绝。证据：`tests/test_lock_signers.py`。

---

## 4. 追溯矩阵：控制点 → 实现 → 证据

| 控制点 | 实现位置 | 运行时证据 | 测试证据 |
| --- | --- | --- | --- |
| 身份与令牌 | `src/pmx/gov/auth.py`、`src/pmx/api/app.py` | 登录返回令牌、`/auth/me`、登出 | `tests/test_auth.py` |
| 口令与锁定 | `src/pmx/gov/passwords.py`、`src/pmx/gov/auth.py` | 登录失败/锁定/登录成功审计；锁定期返回 429 | `tests/test_auth.py` |
| 二次认证 | `src/pmx/gov/totp.py`、`src/pmx/gov/second_factor.py` | 激活/重置/签署前认证审计；动态码重放被拒 | `tests/test_totp.py` |
| 能力授权 | `src/pmx/gov/service.py`、`src/pmx/bootstrap.py` | 审计中的 `authorize` 事件 | `tests/test_gov.py`、`tests/test_navigation.py` |
| 角色互斥 / 四眼 | `src/pmx/gov/service.py`、`src/pmx/rep/service.py` | 拒绝审计事件与冲突原因 | `tests/test_review_report.py`、`tests/test_project_admin.py` |
| 电子签名 | `src/pmx/gov/quality.py` | 签名表、签名哈希、撤销记录 | `tests/test_signature_validity.py` |
| 审计追踪 | `src/pmx/audit.py` | 审计事件（前后值、原因、trace_id） | `tests/test_audit_concurrency.py`、`tests/test_audit_query.py` |
| 链完整性检查 | `src/pmx/gov/audit_check.py` | `audit_check/verify` 事件、CLI 退出码 | `tests/test_audit_check.py` |
| 报告审批与归档 | `src/pmx/rep/service.py`、`src/pmx/api/app.py` | 报告状态、归档包哈希 | `tests/test_review_report.py`、`tests/test_report_templates.py` |
| 数据导出与哈希 | `src/pmx/dat/xpt.py`、`src/pmx/reg/package.py` | 导出记录、下载前重算哈希 | `tests/test_export.py`、`tests/test_reg_package.py` |
| 运行可复现 | `src/pmx/run/service.py`、`src/pmx/engine/registry.py` | 引擎/数据/环境三要素、GoF 诊断 | `tests/test_run_diagnostics.py`、`tests/test_engine_registry.py`、`tests/test_reproduce_run.py` |
| 日志脱敏 | `src/pmx/run/observability.py` | 脱敏计数、扫描违规清单 | `tests/test_observability.py` |

---

## 5. 审计时的取证步骤

按顺序执行，结果可直接贴进验证/审计记录：

1. **仓库基线**：`python scripts/stats.py --check`（文档与代码一致）。
2. **自动化测试**：`python -m pytest -q`（全量）。
3. **审计链例行校验**：`python -m pmx.gov.audit_check`；
   退出码 `0` 为完整，`2` 为断链，stdout 为单行 JSON（含断链 seq）。
4. **审计导出**：`GET /api/v1/gov/audit/export`，保存 CSV 与响应头
   `X-Audit-Chain-Ok` / `X-Audit-Broken-Seq`。
5. **签名有效性**：`GET /api/v1/rep/reports/{id}/signatures`，
   核对 `valid` 与 `invalid_reason`。
6. **申报包完整性**：核对包内 `checksums.sha256` 与接口返回的 `sha256`。

---

## 6. 责任边界

- **平台负责**：技术控制（身份、权限、审计、签名、哈希、导出）与其自动化证据。
- **机构负责**：验证方案与签批、培训与资质、书面签署制度、受控文档管理、
  留存期限与法律保留策略、备份介质与恢复演练、生产身份源接入。
- 本文件不替代机构的合规评估；差距关闭后应更新本文件并留下评审记录。

---

## 7. 变更记录

| 日期 | 变更 | 说明 |
| --- | --- | --- |
| 2026-10-21 | 初版 | 基于当前仓库能力与 `docs/工作台完善点清单.md` §1–§33 编制 |
| 2026-10-21 | 关闭 11.200 数据集锁 P0 | 锁库改为逐人签署（`POST /dat/datasets/{code}/lock/sign`），签名人只认当前身份；旧一次性接口在 VAL/PROD 拒绝代签；新增能力位 `dat.dataset.sign`（需重新执行 `python -m pmx.bootstrap` 才会进入已有库的生效矩阵） |
