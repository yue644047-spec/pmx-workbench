-- 003_roles.sql —— 按域拆分角色：每个域只能碰自己的表
-- 跨域直连他域表由数据库层拒绝（PLT-01 验收②）

DO $$ BEGIN CREATE ROLE pmx_ai NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT SELECT, INSERT, UPDATE ON ai_artifact TO pmx_ai;
GRANT SELECT, INSERT, UPDATE ON ai_call TO pmx_ai;
GRANT SELECT, INSERT, UPDATE ON ai_knowledge_doc TO pmx_ai;

DO $$ BEGIN CREATE ROLE pmx_ana NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT SELECT, INSERT, UPDATE ON ana_deviation TO pmx_ana;
GRANT SELECT, INSERT, UPDATE ON ana_nca_result TO pmx_ana;
GRANT SELECT, INSERT, UPDATE ON ana_outlier_decision TO pmx_ana;
GRANT SELECT, INSERT, UPDATE ON ana_plan TO pmx_ana;
GRANT SELECT, INSERT, UPDATE ON ana_review TO pmx_ana;
GRANT SELECT, INSERT, UPDATE ON ana_run TO pmx_ana;

DO $$ BEGIN CREATE ROLE pmx_dat NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT SELECT, INSERT, UPDATE ON dat_dataset_version TO pmx_dat;
GRANT SELECT, INSERT, UPDATE ON dat_export TO pmx_dat;
GRANT SELECT, INSERT, UPDATE ON dat_field_permission TO pmx_dat;
GRANT SELECT, INSERT, UPDATE ON dat_lineage_edge TO pmx_dat;

DO $$ BEGIN CREATE ROLE pmx_ext NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT SELECT, INSERT, UPDATE ON ext_backlog_alert TO pmx_ext;
GRANT SELECT, INSERT, UPDATE ON ext_field TO pmx_ext;
GRANT SELECT, INSERT, UPDATE ON ext_import_record TO pmx_ext;
GRANT SELECT, INSERT, UPDATE ON ext_job TO pmx_ext;
GRANT SELECT, INSERT, UPDATE ON ext_mapping_rule TO pmx_ext;
GRANT SELECT, INSERT, UPDATE ON ext_mapping_ruleset TO pmx_ext;
GRANT SELECT, INSERT, UPDATE ON ext_qc_report TO pmx_ext;
GRANT SELECT, INSERT, UPDATE ON ext_upload_session TO pmx_ext;

DO $$ BEGIN CREATE ROLE pmx_gov NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT INSERT, SELECT ON gov_audit_event TO pmx_gov;
REVOKE UPDATE, DELETE ON gov_audit_event FROM pmx_gov;
GRANT SELECT, INSERT, UPDATE ON gov_gate_record TO pmx_gov;
GRANT SELECT, INSERT, UPDATE ON gov_matrix_version TO pmx_gov;
GRANT SELECT, INSERT, UPDATE ON gov_permission_entry TO pmx_gov;
GRANT SELECT, INSERT, UPDATE ON gov_signature TO pmx_gov;
GRANT SELECT, INSERT, UPDATE ON gov_user TO pmx_gov;
GRANT SELECT, INSERT, UPDATE ON gov_user_role TO pmx_gov;

DO $$ BEGIN CREATE ROLE pmx_mod NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT SELECT, INSERT, UPDATE ON mod_definition TO pmx_mod;
GRANT SELECT, INSERT, UPDATE ON mod_parameter_estimate TO pmx_mod;
GRANT SELECT, INSERT, UPDATE ON mod_recompute TO pmx_mod;
GRANT SELECT, INSERT, UPDATE ON mod_reproducibility TO pmx_mod;
GRANT SELECT, INSERT, UPDATE ON mod_value_suggestion TO pmx_mod;

DO $$ BEGIN CREATE ROLE pmx_prj NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT SELECT, INSERT, UPDATE ON prj_project TO pmx_prj;

DO $$ BEGIN CREATE ROLE pmx_rep NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT SELECT, INSERT, UPDATE ON rep_archive TO pmx_rep;
GRANT SELECT, INSERT, UPDATE ON rep_report TO pmx_rep;

DO $$ BEGIN CREATE ROLE pmx_run NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT SELECT, INSERT, UPDATE ON run_checkpoint TO pmx_run;
GRANT SELECT, INSERT, UPDATE ON run_engine TO pmx_run;
GRANT SELECT, INSERT, UPDATE ON run_event TO pmx_run;
GRANT SELECT, INSERT, UPDATE ON run_notification TO pmx_run;
GRANT SELECT, INSERT, UPDATE ON run_notification_record TO pmx_run;
GRANT SELECT, INSERT, UPDATE ON run_project_quota TO pmx_run;
GRANT SELECT, INSERT, UPDATE ON run_task TO pmx_run;

-- 各域角色可见性：只给本域表的权限，不授其它域
-- （上面逐表 GRANT 已实现；这里显式撤销 public 的默认权限）
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
