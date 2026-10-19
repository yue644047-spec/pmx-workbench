-- infra/db/verify_rls.sql —— 在真机 PostgreSQL 上验行级安全与审计只追加
-- 用法：psql -p 55432 -U pmx -d pmx -v ON_ERROR_STOP=1 -f infra/db/verify_rls.sql
-- 结论以 NOTICE 打印；任一断言不成立即报错退出（可用于 VAL/PROD 的部署后自检）。

\set ON_ERROR_STOP on

-- 1) 造两个项目的数据。注意：要验 RLS 必须用**带 project_id 的表**，
--    prj_project 是项目登记表本身（它的主键是 id），从来就不该按 project_id 隔离。
INSERT INTO dat_dataset_version (dataset_code, version, project_id, layer, domain,
                                 source_object_key, source_sha256, derived_from,
                                 mapping_version, controlled_terms_version, owner_id,
                                 locked, qc_report_id, signatures, created_by, created_at)
VALUES ('DS-A', 1, 'prj-AAA', 'L0', 'RAW', 'l0/a.csv', repeat('a', 64), '', '', '', 'u1',
        TRUE, '', '{}'::jsonb, 'pmx', now()),
       ('DS-B', 1, 'prj-BBB', 'L0', 'RAW', 'l0/b.csv', repeat('b', 64), '', '', '', 'u1',
        TRUE, '', '{}'::jsonb, 'pmx', now())
ON CONFLICT (dataset_code, version) DO NOTHING;

-- 2) 非属主角色 + 设置项目上下文：应只看到本项目
SET ROLE pmx_dat;
SET pmx.project_id = 'prj-AAA';
DO $$
DECLARE n integer;
BEGIN
  SELECT count(*) INTO n FROM dat_dataset_version;
  IF n <> 1 THEN
    RAISE EXCEPTION 'RLS 失败：项目 A 上下文应只看到 1 行，实际 %', n;
  END IF;
  RAISE NOTICE 'PASS：项目上下文只看到本项目数据（% 行）', n;
END $$;

-- 3) 缺上下文：必须 0 行（fail-closed，不兜底返回全量）
RESET pmx.project_id;
DO $$
DECLARE n integer;
BEGIN
  SELECT count(*) INTO n FROM dat_dataset_version;
  IF n <> 0 THEN
    RAISE EXCEPTION 'RLS 失败：未设置项目上下文却看到 % 行（应为 0，fail-closed）', n;
  END IF;
  RAISE NOTICE 'PASS：未设置项目上下文时返回 0 行（fail-closed）';
END $$;

-- 4) 跨项目不可见（上下文切到 B，A 的数据查不到）
SET pmx.project_id = 'prj-BBB';
DO $$
DECLARE n integer;
BEGIN
  SELECT count(*) INTO n FROM dat_dataset_version WHERE dataset_code = 'DS-A';
  IF n <> 0 THEN
    RAISE EXCEPTION 'RLS 失败：项目 B 上下文能看到项目 A 的数据';
  END IF;
  RAISE NOTICE 'PASS：跨项目数据不可见';
END $$;
RESET ROLE;

-- 5) 审计表：可插入可读取，但 UPDATE/DELETE 必须被触发器拒绝
INSERT INTO gov_audit_event (seq, occurred_at, occurred_at_iso, actor_id, actor_roles, action,
                             object_type, object_id, outcome, reason, before_json, after_json,
                             trace_id, prev_hash, payload_hash, chain_hash)
VALUES (9001, now(), now()::text, 'tester', '', 'create', 'selftest', 'x', 'allow',
        'rls 自检', '', '', '', repeat('0', 64), repeat('1', 64), repeat('2', 64));

DO $$
BEGIN
  BEGIN
    UPDATE gov_audit_event SET reason = '篡改' WHERE seq = 9001;
    RAISE EXCEPTION '审计表保护失败：UPDATE 竟然成功了';
  EXCEPTION
    WHEN SQLSTATE '55000' THEN
      RAISE NOTICE 'PASS：审计表 UPDATE 被拒（append-only 生效）';
  END;
  BEGIN
    DELETE FROM gov_audit_event WHERE seq = 9001;
    RAISE EXCEPTION '审计表保护失败：DELETE 竟然成功了';
  EXCEPTION
    WHEN SQLSTATE '55000' THEN
      RAISE NOTICE 'PASS：审计表 DELETE 被拒（append-only 生效）';
  END;
END $$;

-- 6) 清理自检数据（审计行不删：append-only 的代价，保留作为自检痕迹）
RESET ROLE;
DELETE FROM dat_dataset_version WHERE dataset_code IN ('DS-A', 'DS-B');

\echo '=== 行级安全与审计只追加：全部断言通过 ==='
