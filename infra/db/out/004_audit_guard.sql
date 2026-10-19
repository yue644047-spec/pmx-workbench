-- 004_audit_guard.sql —— 审计表只追加（应用层保护之外的第二道闸）
-- 应用层已有 ORM 只读保护（src/pmx/audit.py），这里在数据库层再封一次

CREATE OR REPLACE FUNCTION pmx_block_audit_mutation() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION '审计表为 append-only：禁止 % 操作', TG_OP
    USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS gov_audit_event_no_update ON gov_audit_event;
CREATE TRIGGER gov_audit_event_no_update
  BEFORE UPDATE OR DELETE ON gov_audit_event
  FOR EACH ROW EXECUTE FUNCTION pmx_block_audit_mutation();

-- 哈希链：seq 与 prev_hash 组合唯一，防止并发写入造成分叉
CREATE UNIQUE INDEX IF NOT EXISTS gov_audit_event_seq_uniq ON gov_audit_event (seq);
