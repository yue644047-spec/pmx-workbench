import React, { useCallback, useEffect, useState } from "react";
import { Button, InlineLoading, InlineNotification, Select, SelectItem, Tag, TextInput }
  from "@carbon/react";
import { friendlyDetail } from "./messages.js";
import { authHeaders } from "./api.js";


// 参数库（P1-FE-07）。
// 三条口径必须写在界面上，而不是只活在文档里：
//   ① 验证状态是**读取时重算**的，别把它当成一个存下来的事实；
//   ② 跨人群套用一定有适用性警告；
//   ③ 未人工确认的初值建议不得进入正式拟合（服务端会拒，界面先挡住）。
const POPULATIONS = ["健康志愿者", "患者", "儿童", "老年", "肾功能不全", "肝功能不全", "动物"];

function read_json(response) {
  return response.json().then((body) => {
    if (!response.ok) {
      throw new Error(`${body.code || response.status}：${friendlyDetail(body.detail) || response.statusText}`);
    }
    return body;
  });
}

function Params({ params }) {
  const entries = Object.entries(params || {});
  if (entries.length === 0) return <span className="pmx-muted">无</span>;
  return (
    <span className="pmx-mono">
      {entries.map(([key, value], index) => (
        <span key={key}>
          {index > 0 && " · "}
          {key}={typeof value === "number" ? value : String(value)}
        </span>
      ))}
    </span>
  );
}

export default function ParamsView() {
  const [filters, setFilters] = useState({ drug: "", population: "", structure: "",
                                           target_population: "" });
  const [estimates, setEstimates] = useState(null);
  const [meta, setMeta] = useState({});
  const [lineage, setLineage] = useState(null);
  const [current, setCurrent] = useState("");
  const [suggestions, setSuggestions] = useState(null);
  const [form, setForm] = useState({ model_ref: "", drug: "", target_population: "患者" });
  const [notice, setNotice] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    const query = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => { if (value) query.set(key, value); });
    fetch(`/api/v1/mod/parameters?${query.toString()}`, { headers: authHeaders() })
      .then(read_json)
      .then((body) => { setEstimates(body.data); setMeta(body.meta || {}); setError(null); })
      .catch((err) => setError(err.message));
    fetch("/api/v1/mod/suggestions", { headers: authHeaders() })
      .then(read_json)
      .then((body) => setSuggestions(body))
      .catch(() => setSuggestions({ data: [], meta: { pending: 0 } }));
  }, [filters]);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    if (!current) { setLineage(null); return; }
    let alive = true;
    fetch(`/api/v1/mod/parameters/${encodeURIComponent(current)}/lineage`,
          { headers: authHeaders() })
      .then(read_json)
      .then((body) => { if (alive) setLineage(body.data); })
      .catch((err) => { if (alive) setLineage({ chain: [], error: err.message }); });
    return () => { alive = false; };
  }, [current]);

  async function post(path, body, success_text = "已完成") {
    setBusy(true);
    setNotice(null);
    try {
      const response = await fetch(`/api/v1${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify(body || {}),
      });
      const parsed = await read_json(response);
      setNotice({ kind: "success", text: success_text });
      load();
      return parsed.data;
    } catch (err) {
      setNotice({ kind: "error", text: err.message });
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function create_suggestion() {
    if (!form.model_ref.trim() || !form.drug.trim()) {
      setNotice({ kind: "error", text: "模型引用与药名都要填（参数库里按药名检索）" });
      return;
    }
    const created = await post("/mod/suggestions", {
      model_ref: form.model_ref.trim(), drug: form.drug.trim(),
      target_population: form.target_population,
    });
    if (created) {
      setNotice({ kind: "success", text: `已生成建议 ${created.suggestion_id}（${created.source === "ai" ? "AI" : "参数库"}），确认后才能进入拟合` });
    }
  }

  return (
    <>
      <section className="pmx-section">
        <div className="pmx-section__head">
          <h2>参数库</h2>
          <span className="pmx-muted">
            验证状态读取时重算；跨人群套用会给出警告。
          </span>
        </div>

        {error && (
          <InlineNotification kind="error" lowContrast title="读取参数库失败" subtitle={error} />
        )}
        {notice && (
          <InlineNotification kind={notice.kind === "error" ? "error" : "success"}
                              lowContrast title={notice.kind === "error" ? "操作被拒" : "已执行"}
                              subtitle={notice.text} />
        )}

        <div className="pmx-inline" data-testid="params-filter">
          <TextInput id="filter-drug" labelText="药名" size="sm" value={filters.drug}
                     onChange={(event) => setFilters({ ...filters, drug: event.target.value })} />
          <Select id="filter-population" labelText="来源人群" size="sm"
                  value={filters.population}
                  onChange={(event) => setFilters({ ...filters, population: event.target.value })}>
            <SelectItem value="" text="不限" />
            {POPULATIONS.map((item) => <SelectItem key={item} value={item} text={item} />)}
          </Select>
          <Select id="filter-target" labelText="目标人群（给警告用）" size="sm"
                  value={filters.target_population}
                  onChange={(event) => setFilters({ ...filters,
                                                    target_population: event.target.value })}>
            <SelectItem value="" text="不比较" />
            {POPULATIONS.map((item) => <SelectItem key={item} value={item} text={item} />)}
          </Select>
          <TextInput id="filter-structure" labelText="结构模型" size="sm"
                     value={filters.structure}
                     onChange={(event) => setFilters({ ...filters, structure: event.target.value })} />
        </div>

        {!estimates && <InlineLoading description="读取参数估计…" />}
        {estimates && estimates.length === 0 && (
          <p className="pmx-empty">
            参数库里还没有符合条件的条目。参数只能从**已验证**的来源入库：
            一条已放行的质量门记录，或一个通过基准验证的引擎版本。
            <br />先建模并通过评审，再回来检索；这里不会出现「凭经验填的参考值」。
          </p>
        )}
        {estimates && estimates.length > 0 && (
          <table className="pmx-table" data-testid="params-list">
            <thead>
              <tr><th>药 / 人群</th><th>结构</th><th>途径 / 剂量</th><th>参数</th>
                  <th>来源模型</th><th>验证</th><th>选择</th></tr>
            </thead>
            <tbody>
              {estimates.map((item) => (
                <tr key={item.estimate_id}
                    className={item.estimate_id === current ? "pmx-row is-selected" : "pmx-row"}>
                  <td>
                    {item.drug}
                    <div className="pmx-muted">{item.population}</div>
                    {item.applicability_warning && (
                      <div className="pmx-warn" data-testid="applicability-warning">
                        {item.applicability_warning}
                      </div>
                    )}
                  </td>
                  <td>{item.structure || "—"}</td>
                  <td>{item.route || "—"}<div className="pmx-muted">{item.dose_range || ""}</div></td>
                  <td><Params params={item.params} /></td>
                  <td className="pmx-mono">{item.source_model}</td>
                  <td>
                    <Tag type={item.verified ? "green" : "red"} size="sm">
                      {item.verified ? "已验证" : "未验证"}
                    </Tag>
                    <div className="pmx-muted">{item.verification_detail}</div>
                  </td>
                  <td>
                    <button type="button" className="pmx-ws__chip"
                            onClick={() => setCurrent(item.estimate_id)}>
                      {item.estimate_id === current ? "已选择" : "看血缘"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {estimates && estimates.some((item) => item.applicability_warning) && (
          <p className="pmx-warn">
            黄色提示是跨人群套用警告：同一个药换了人群，适用性必须有人评估，不能因为参数一样就直接用。
          </p>
        )}
      </section>

      <section className="pmx-section">
        <h2>血缘（{current || "未选择"}）</h2>
        {!current && <p className="pmx-empty">选一条参数估计，看它从哪来、凭什么算已验证。</p>}
        {current && !lineage && <InlineLoading description="读取血缘…" />}
        {lineage && lineage.error && (
          <p className="pmx-empty">血缘读取失败：{lineage.error}</p>
        )}
        {lineage && !lineage.error && (
          <>
            <ol className="pmx-steps" data-testid="param-lineage">
              {(lineage.chain || []).map((step, index) => (
                <li key={index}>
                  <strong>{step.step}</strong>：<span className="pmx-mono">{step.ref}</span>
                  {step.verified !== undefined && (
                    <span className="pmx-muted">
                      {step.verified ? "（当前有效）" : `（当前不可用：${step.detail}）`}
                    </span>
                  )}
                  {step.note && <span className="pmx-muted">（{step.note}）</span>}
                </li>
              ))}
            </ol>
            <p className="pmx-muted">
              血缘完整 = {lineage.complete ? "是（验证依据当前仍有效）" : "否（验证依据已失效，引用这条参数要重新确认）"}。
            </p>
          </>
        )}
      </section>

      <section className="pmx-section">
        <h2>初值建议</h2>
        <p className="pmx-muted" data-testid="suggestion-rule">
          未人工确认的建议不得进入正式拟合：先「确认」，再「送进拟合」。
          来源是 AI 的建议同样要确认，确认动作会写进审计。
        </p>

        <div className="pmx-inline" data-testid="suggestion-form">
          <TextInput id="sug-model" labelText="模型引用" size="sm" value={form.model_ref}
                     placeholder="例如 model-vanc-1"
                     onChange={(event) => setForm({ ...form, model_ref: event.target.value })} />
          <TextInput id="sug-drug" labelText="药名" size="sm" value={form.drug}
                     placeholder="例如 万古霉素"
                     onChange={(event) => setForm({ ...form, drug: event.target.value })} />
          <Select id="sug-population" labelText="目标人群" size="sm" value={form.target_population}
                  onChange={(event) => setForm({ ...form, target_population: event.target.value })}>
            {POPULATIONS.map((item) => <SelectItem key={item} value={item} text={item} />)}
          </Select>
          <Button size="sm" disabled={busy} onClick={create_suggestion}
                  data-testid="suggestion-create">
            {busy ? "提交中…" : "从参数库取初值"}
          </Button>
        </div>

        {!suggestions && <InlineLoading description="读取建议…" />}
        {suggestions && (suggestions.data || []).length === 0 && (
          <p className="pmx-empty">
            还没有初值建议。上面填模型引用与药名，系统会按药名在参数库里找可用估计；
            找不到就明确拒绝，不会凭空给一个数。
          </p>
        )}
        {suggestions && (suggestions.data || []).length > 0 && (
          <table className="pmx-table" data-testid="suggestion-list">
            <thead>
              <tr><th>建议</th><th>来源</th><th>参数</th><th>适用性</th><th>状态</th><th>操作</th></tr>
            </thead>
            <tbody>
              {(suggestions.data || []).map((item) => (
                <tr key={item.suggestion_id} className="pmx-row">
                  <td className="pmx-mono">
                    {item.suggestion_id}
                    <div className="pmx-muted">{item.model_ref} · 目标 {item.target_population}</div>
                  </td>
                  <td>
                    <Tag type={item.source === "ai" ? "purple" : "cool-gray"} size="sm">
                      {item.source_text}
                    </Tag>
                  </td>
                  <td><Params params={item.params} /></td>
                  <td>
                    {(item.warnings || []).length === 0 && <span className="pmx-muted">无警告</span>}
                    {(item.warnings || []).map((warning, index) => (
                      <div key={index} className="pmx-warn">{warning.message}</div>
                    ))}
                  </td>
                  <td>
                    {item.applied ? (
                      <Tag type="green" size="sm">已进入拟合</Tag>
                    ) : item.confirmed_by ? (
                      <Tag type="blue" size="sm">已确认 · {item.confirmed_by}</Tag>
                    ) : (
                      <Tag type="red" size="sm">待人工确认</Tag>
                    )}
                  </td>
                  <td>
                    <Button kind="tertiary" size="sm" disabled={busy || Boolean(item.confirmed_by)}
                            data-testid={`suggestion-confirm-${item.suggestion_id}`}
                            onClick={() => post(`/mod/suggestions/${item.suggestion_id}/confirm`,
                                                { comment: "人工确认初值" },
                                                "已确认，动作已写进审计")}>
                      确认
                    </Button>
                    <Button kind="primary" size="sm"
                            disabled={busy || !item.confirmed_by || item.applied}
                            data-testid={`suggestion-apply-${item.suggestion_id}`}
                            onClick={() => post(`/mod/suggestions/${item.suggestion_id}/apply`, {},
                                                "初值已进入正式拟合")}>
                      送进拟合
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
