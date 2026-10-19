-- 005_partitions.sql —— 大表按月分区骨架
-- 说明：分区改动属结构化变更，须前向兼容并走变更控制（PRJ-05）

-- gov_audit_event：按 occurred_at 月分区（示例保留 24 个月，历史转归档表）
-- ALTER TABLE gov_audit_event PARTITION BY RANGE (occurred_at);
-- CREATE TABLE gov_audit_event_202601 PARTITION OF gov_audit_event
--   FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');

-- run_task：按 created_at 月分区（示例保留 24 个月，历史转归档表）
-- ALTER TABLE run_task PARTITION BY RANGE (created_at);
-- CREATE TABLE run_task_202601 PARTITION OF run_task
--   FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');

-- ana_run：按 created_at 月分区（示例保留 24 个月，历史转归档表）
-- ALTER TABLE ana_run PARTITION BY RANGE (created_at);
-- CREATE TABLE ana_run_202601 PARTITION OF ana_run
--   FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');

-- ai_call：按 created_at 月分区（示例保留 24 个月，历史转归档表）
-- ALTER TABLE ai_call PARTITION BY RANGE (created_at);
-- CREATE TABLE ai_call_202601 PARTITION OF ai_call
--   FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');
