import React, { useEffect, useMemo, useState } from "react";
import {
  Button,
  InlineLoading,
  InlineNotification,
  Select,
  SelectItem,
  Tag,
  TextArea,
  TextInput,
} from "@carbon/react";
import { authHeaders } from "./api.js";

// 导入映射向导（P1-FE-05）。
// 真实数据的列名不会刚好叫 TIME/CONC，没有这一步就只能用演示数据。
// 流程：贴样本 → 解析列名并取候选 → 逐列确认目标变量/术语 → 起草 → 预览 → 复核/生效。
const SAMPLE = "受试者编号,时间,浓度,给药途径\nS1,0,0.0,ORAL\nS1,1,8.2,ORAL\nS1,4,5.1,ORAL\n";

function parseCsv(text) {
  const lines = (text || "").split(/\r?\n/).filter((line) => line.trim());
  if (lines.length < 2) return { columns: [], rows: [] };
  const header = lines[0].split(",").map((cell) => cell.trim());
  const rows = lines.slice(1).map((line) => {
    const cells = line.split(",");
    const row = {};
    header.forEach((name, index) => { row[name] = (cells[index] || "").trim(); });
    return row;
  });
  return { columns: header, rows };
}

export default function MappingView({ projectId }) {
  const [sample, setSample] = useState(SAMPLE);
  const [catalog, setCatalog] = useState(null);
  const [rules, setRules] = useState([]);
  const [rulesetId, setRulesetId] = useState("");
  const [versions, setVersions] = useState([]);
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const parsed = useMemo(() => parseCsv(sample), [sample]);

  useEffect(() => {
    fetch("/api/v1/ext/mapping/catalog", { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        return body;
      })
      .then((body) => setCatalog(body.data))
      .catch((err) => setError(`读取目标变量目录失败：${err.message}`));
  }, []);

  const refreshVersions = () => {
    if (!projectId) return;
    fetch(`/api/v1/ext/mapping/rulesets?project_id=${encodeURIComponent(projectId)}`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        return body;
      })
      .then((body) => setVersions(body.data || []))
      .catch(() => setVersions([]));
  };

  useEffect(refreshVersions, [projectId]);

  const suggest = async () => {
    setBusy(true);
    setError(null);
    setPreview(null);
    try {
      const res = await fetch(
        `/api/v1/ext/mapping/candidates?columns=${encodeURIComponent(parsed.columns.join(","))}`,
        { headers: authHeaders() });
      const body = await res.json();
      if (!res.ok) throw new Error(body.detail || res.statusText);
      setRules(body.data.map((item) => ({
        source_column: item.source_column,
        target_variable: item.target_variable,
        basis: item.basis,
        terms: {},
        justification: "",
      })));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const updateRule = (index, patch) => {
    setRules((prev) => prev.map((rule, i) => (i === index ? { ...rule, ...patch } : rule)));
  };

  const buildPayload = () => rules
    .filter((rule) => rule.target_variable)
    .map((rule) => ({
      source_column: rule.source_column,
      target_variable: rule.target_variable,
      terms: rule.terms,
      justification: rule.justification,
      source_dataset: "RAW",
    }));

  const draft = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/v1/ext/mapping/rulesets", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ project_id: projectId, target_standard: "SDTM",
                               rules: buildPayload() }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setRulesetId(body.data.id);
      setPreview(null);
      refreshVersions();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const runPreview = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch(`/api/v1/ext/mapping/rulesets/${rulesetId}/preview`, {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ rows: parsed.rows }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setPreview(body.data);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const advance = (action, label) => async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch(`/api/v1/ext/mapping/rulesets/${rulesetId}/${action}`, {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      refreshVersions();
    } catch (err) {
      setError(`${label}失败：${err.message}`);
    } finally {
      setBusy(false);
    }
  };

  if (!projectId) {
    return (
      <section className="pmx-section">
        <h2>导入映射向导</h2>
        <p className="pmx-empty">先选一个项目：映射规则是项目级资产，不能跨项目复用。</p>
      </section>
    );
  }

  const effective = versions.find((item) => item.status === "effective");

  return (
    <section className="pmx-section">
      <h2>导入映射向导</h2>
      <p className="pmx-muted">
        贴一份真实数据的表头与几行样本，系统给候选映射；确认后起草规则集，
        再由另一个人复核、生效。受控术语（性别、途径、单位等）必须绑定才能保存。
      </p>

      <TextArea id="mapping-sample" labelText="样本数据（第一行是表头，逗号分隔）" rows={4}
                value={sample} onChange={(event) => setSample(event.target.value)}
                data-testid="mapping-sample" />

      <div className="pmx-actions">
        <Button size="sm" disabled={busy || parsed.columns.length === 0} onClick={suggest}
                data-testid="mapping-suggest">解析列名并取候选</Button>
        <span className="pmx-muted">
          {parsed.columns.length ? `识别到 ${parsed.columns.length} 列 / ${parsed.rows.length} 行样本` : "还没有表头"}
        </span>
      </div>

      {error && (
        <InlineNotification kind="error" lowContrast title="映射操作被拒"
                            subtitle={`${error}（该区块单独降级）`} />
      )}

      {rules.length > 0 && (
        <div className="pmx-table-wrap">
          <table className="pmx-table" data-testid="mapping-rules">
            <thead>
              <tr>
                <th>源列</th>
                <th>候选依据</th>
                <th>目标变量</th>
                <th>受控术语</th>
                <th>一源多目标时的理由</th>
              </tr>
            </thead>
            <tbody>
              {rules.map((rule, index) => {
                const selected = catalog?.variables?.find(
                  (item) => item.name === rule.target_variable);
                return (
                  <tr key={rule.source_column} className="pmx-row">
                    <td className="pmx-mono">{rule.source_column}</td>
                    <td className="pmx-muted">{rule.basis || "—"}</td>
                    <td>
                      <Select id={`target-${index}`} size="sm" labelText=""
                              value={rule.target_variable}
                              onChange={(event) => updateRule(index, { target_variable: event.target.value })}>
                        <SelectItem value="" text="（不映射）" />
                        {(catalog?.variables || []).map((item) => (
                          <SelectItem key={item.name} value={item.name}
                                      text={`${item.name} · ${item.label}`} />
                        ))}
                      </Select>
                    </td>
                    <td>
                      {selected?.requires_terms ? (
                        <Select id={`terms-${index}`} size="sm" labelText=""
                                value={rule.terms[rule.target_variable] || ""}
                                onChange={(event) => updateRule(index, {
                                  terms: { [rule.target_variable]: event.target.value },
                                })}>
                          <SelectItem value="" text="（必须绑定）" />
                          {Object.keys(catalog?.term_sets || {}).map((name) => (
                            <SelectItem key={name} value={name} text={name} />
                          ))}
                        </Select>
                      ) : <span className="pmx-muted">—</span>}
                    </td>
                    <td>
                      <TextInput id={`justify-${index}`} size="sm" labelText=""
                                 value={rule.justification}
                                 onChange={(event) => updateRule(index, { justification: event.target.value })} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {rules.length > 0 && (
        <div className="pmx-actions">
          <Button size="sm" disabled={busy} onClick={draft} data-testid="mapping-draft">起草规则集</Button>
          <Button size="sm" kind="tertiary" disabled={busy || !rulesetId} onClick={runPreview}
                  data-testid="mapping-preview">用样本预览</Button>
          <Button size="sm" kind="tertiary" disabled={busy || !rulesetId}
                  onClick={advance("review", "复核")} data-testid="mapping-review">复核</Button>
          <Button size="sm" kind="tertiary" disabled={busy || !rulesetId}
                  onClick={advance("publish", "生效")} data-testid="mapping-publish">生效</Button>
        </div>
      )}

      {preview && (
        <div data-testid="mapping-preview-result">
          <h3>预览结果（{preview.rule_count} 条规则）</h3>
          {preview.unmapped_columns.length > 0 && (
            <p className="pmx-warn">
              这些列没有映射，导入后会被忽略：{preview.unmapped_columns.join("、")}
            </p>
          )}
          {preview.term_violations.length > 0 && (
            <p className="pmx-warn">
              受控术语违规 {preview.term_violations.length} 处（例如
              「{preview.term_violations[0].row_value}」不属于
              {preview.term_violations[0].term_set}），真实导入会被拦截。
            </p>
          )}
          <pre className="pmx-pre">{JSON.stringify(preview.preview, null, 2)}</pre>
        </div>
      )}

      <h3>版本与状态</h3>
      {versions.length === 0 ? (
        <p className="pmx-empty">这个项目还没有映射规则集。起草一份，再找另一个人复核。</p>
      ) : (
        <ul className="pmx-list" data-testid="mapping-versions">
          {versions.map((item) => (
            <li key={item.id}>
              <Tag type={item.status === "effective" ? "green" : "gray"} size="sm">
                {item.status_text}
              </Tag>
              <span className="pmx-mono">{item.ref}</span>
              <span className="pmx-muted">
                起草 {item.author || "—"} / 复核 {item.reviewer || "—"}
              </span>
            </li>
          ))}
        </ul>
      )}
      {effective && (
        <p className="pmx-muted" data-testid="mapping-effective">
          当前生效版本：{effective.ref}
        </p>
      )}
    </section>
  );
}
