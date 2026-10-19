-- 002_rls.sql —— 行级安全：按 project_id 隔离；**缺设置即拒绝**
-- 要求：策略缺失时查询必须被拒绝，不能兜底返回全量行（PLT-01 验收①）

DO $$ BEGIN CREATE ROLE pmx_app NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE ROLE pmx_rls_reader NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- 缺 project 设置时返回 NULL，比较结果不为真 → 不返回任何行（fail-closed）
CREATE OR REPLACE FUNCTION pmx_current_project() RETURNS text AS $$
  SELECT NULLIF(current_setting('pmx.project_id', true), '');
$$ LANGUAGE sql STABLE;

ALTER TABLE ai_artifact ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_artifact FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_artifact_project ON ai_artifact;
DROP POLICY IF EXISTS ai_artifact_project ON ai_artifact;
CREATE POLICY ai_artifact_project ON ai_artifact
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE ai_call ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_call FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_call_project ON ai_call;
DROP POLICY IF EXISTS ai_call_project ON ai_call;
CREATE POLICY ai_call_project ON ai_call
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE ai_knowledge_doc ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_knowledge_doc FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_knowledge_doc_project ON ai_knowledge_doc;
DROP POLICY IF EXISTS ai_knowledge_doc_project ON ai_knowledge_doc;
CREATE POLICY ai_knowledge_doc_project ON ai_knowledge_doc
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE ana_plan ENABLE ROW LEVEL SECURITY;
ALTER TABLE ana_plan FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ana_plan_project ON ana_plan;
DROP POLICY IF EXISTS ana_plan_project ON ana_plan;
CREATE POLICY ana_plan_project ON ana_plan
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE ana_run ENABLE ROW LEVEL SECURITY;
ALTER TABLE ana_run FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ana_run_project ON ana_run;
DROP POLICY IF EXISTS ana_run_project ON ana_run;
CREATE POLICY ana_run_project ON ana_run
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE dat_dataset_version ENABLE ROW LEVEL SECURITY;
ALTER TABLE dat_dataset_version FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS dat_dataset_version_project ON dat_dataset_version;
DROP POLICY IF EXISTS dat_dataset_version_project ON dat_dataset_version;
CREATE POLICY dat_dataset_version_project ON dat_dataset_version
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE dat_export ENABLE ROW LEVEL SECURITY;
ALTER TABLE dat_export FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS dat_export_project ON dat_export;
DROP POLICY IF EXISTS dat_export_project ON dat_export;
CREATE POLICY dat_export_project ON dat_export
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE dat_lineage_edge ENABLE ROW LEVEL SECURITY;
ALTER TABLE dat_lineage_edge FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS dat_lineage_edge_project ON dat_lineage_edge;
DROP POLICY IF EXISTS dat_lineage_edge_project ON dat_lineage_edge;
CREATE POLICY dat_lineage_edge_project ON dat_lineage_edge
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE ext_backlog_alert ENABLE ROW LEVEL SECURITY;
ALTER TABLE ext_backlog_alert FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ext_backlog_alert_project ON ext_backlog_alert;
DROP POLICY IF EXISTS ext_backlog_alert_project ON ext_backlog_alert;
CREATE POLICY ext_backlog_alert_project ON ext_backlog_alert
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE ext_import_record ENABLE ROW LEVEL SECURITY;
ALTER TABLE ext_import_record FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ext_import_record_project ON ext_import_record;
DROP POLICY IF EXISTS ext_import_record_project ON ext_import_record;
CREATE POLICY ext_import_record_project ON ext_import_record
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE ext_job ENABLE ROW LEVEL SECURITY;
ALTER TABLE ext_job FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ext_job_project ON ext_job;
DROP POLICY IF EXISTS ext_job_project ON ext_job;
CREATE POLICY ext_job_project ON ext_job
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE ext_mapping_ruleset ENABLE ROW LEVEL SECURITY;
ALTER TABLE ext_mapping_ruleset FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ext_mapping_ruleset_project ON ext_mapping_ruleset;
DROP POLICY IF EXISTS ext_mapping_ruleset_project ON ext_mapping_ruleset;
CREATE POLICY ext_mapping_ruleset_project ON ext_mapping_ruleset
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE ext_qc_report ENABLE ROW LEVEL SECURITY;
ALTER TABLE ext_qc_report FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ext_qc_report_project ON ext_qc_report;
DROP POLICY IF EXISTS ext_qc_report_project ON ext_qc_report;
CREATE POLICY ext_qc_report_project ON ext_qc_report
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE ext_upload_session ENABLE ROW LEVEL SECURITY;
ALTER TABLE ext_upload_session FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ext_upload_session_project ON ext_upload_session;
DROP POLICY IF EXISTS ext_upload_session_project ON ext_upload_session;
CREATE POLICY ext_upload_session_project ON ext_upload_session
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

-- gov_audit_event：审计表按角色限制（见 003_roles.sql），不按项目隔离
ALTER TABLE gov_audit_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov_audit_event FORCE ROW LEVEL SECURITY;
CREATE POLICY gov_audit_event_append_only ON gov_audit_event
  FOR INSERT WITH CHECK (true);
CREATE POLICY gov_audit_event_read ON gov_audit_event
  FOR SELECT USING (true);

ALTER TABLE gov_user_role ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov_user_role FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS gov_user_role_project ON gov_user_role;
DROP POLICY IF EXISTS gov_user_role_project ON gov_user_role;
CREATE POLICY gov_user_role_project ON gov_user_role
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE mod_definition ENABLE ROW LEVEL SECURITY;
ALTER TABLE mod_definition FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS mod_definition_project ON mod_definition;
DROP POLICY IF EXISTS mod_definition_project ON mod_definition;
CREATE POLICY mod_definition_project ON mod_definition
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE rep_report ENABLE ROW LEVEL SECURITY;
ALTER TABLE rep_report FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS rep_report_project ON rep_report;
DROP POLICY IF EXISTS rep_report_project ON rep_report;
CREATE POLICY rep_report_project ON rep_report
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE run_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE run_event FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS run_event_project ON run_event;
DROP POLICY IF EXISTS run_event_project ON run_event;
CREATE POLICY run_event_project ON run_event
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE run_notification ENABLE ROW LEVEL SECURITY;
ALTER TABLE run_notification FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS run_notification_project ON run_notification;
DROP POLICY IF EXISTS run_notification_project ON run_notification;
CREATE POLICY run_notification_project ON run_notification
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE run_project_quota ENABLE ROW LEVEL SECURITY;
ALTER TABLE run_project_quota FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS run_project_quota_project ON run_project_quota;
DROP POLICY IF EXISTS run_project_quota_project ON run_project_quota;
CREATE POLICY run_project_quota_project ON run_project_quota
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());

ALTER TABLE run_task ENABLE ROW LEVEL SECURITY;
ALTER TABLE run_task FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS run_task_project ON run_task;
DROP POLICY IF EXISTS run_task_project ON run_task;
CREATE POLICY run_task_project ON run_task
  USING (project_id = pmx_current_project())
  WITH CHECK (project_id = pmx_current_project());
