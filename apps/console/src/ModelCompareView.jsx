import React, { useEffect, useState } from "react";
import { Button, Checkbox, InlineLoading, InlineNotification, Select, SelectItem, Tag, TextInput } from "@carbon/react";
import { authHeaders } from "./api.js";

// 模型比较（MOD-04 最小版）。
// 只并列**已经存在的事实**：定义、参数、协变量、复现状态、关联运行。
// OFV/AIC/BIC 与嵌套检验需要先持久化每次拟合的目标函数值与参数个数，
// 本版没有这些字段，所以屏上直接写明「不判定哪个更好」，不用 UI 假装有结论。
const LIMIT = 3;

function asText(value) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export default function ModelCompareView({ projectId }) {
  const [models, setModels] = useState(null);
  const [selected, setSelected] = useState([]);
  const [result, setResult] = useState(null);
  const [meta, setMeta] = useState({});
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [fitModel, setFitModel] = useState("");
  const [fitOfv, setFitOfv] = useState("");
  const [fitK, setFitK] = useState("2");
  const [fitN, setFitN] = useState("");
  const [fitMethod, setFitMethod] = useState("FO");
  const [fitConverged, setFitConverged] = useState(true);
  const [fitNotice, setFitNotice] = useState(null);

  useEffect(() => {
    if (!projectId) { setModels(null); return; }
    fetch(`/api/v1/mod/models?project_id=${encodeURIComponent(projectId)}`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
        return body;
      })
      .then((body) => {
        setModels(body.data || []);
        setSelected([]);
        setResult(null);
        setError(null);
        setFitModel(body.data?.[0]?.model_id || "");
      })
      .catch((err) => setError(err.message));
  }, [projectId]);

  const toggle = (modelId) => {
    setSelected((current) => {
      if (current.includes(modelId)) return current.filter((item) => item !== modelId);
      if (current.length >= LIMIT) return current;
      return [...current, modelId];
    });
  };

  const compare = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const res = await fetch("/api/v1/mod/compare", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ project_id: projectId, models: selected }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setResult(body.data);
      setMeta(body.meta || {});
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const recordFit = async () => {
    setBusy(true);
    setError(null);
    setFitNotice(null);
    try {
      const res = await fetch("/api/v1/mod/fits", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          project_id: projectId, model: fitModel, ofv: Number(fitOfv),
          n_params: Number(fitK), n_obs: Number(fitN), method: fitMethod,
          converged: fitConverged,
        }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setFitNotice(`已登记 ${body.data.model} 的拟合结果（OFV ${body.data.ofv}）`);
      // 已经选了多个模型就顺手重算一次比较，免得用户再点一次
      if (selected.length >= 2) await compare();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (!projectId) {
    return (
      <section className="pmx-section">
        <h2>模型比较</h2>
        <p className="pmx-empty">先选一个项目：模型比较只在同一个项目内进行。</p>
      </section>
    );
  }

  if (!models) {
    return <div className="pmx-loading"><InlineLoading description="读取模型列表…" /></div>;
  }

  return (
    <section className="pmx-section" data-testid="model-compare">
      <h2>模型比较</h2>
      <p className="pmx-muted">
        并列两个模型的**定义与复现状态**之外，本屏还显示各自关联的运行数。
        它回答的是「哪里不一样」，不是「哪个更好」——优劣判定需要统计口径。
      </p>

      {error && <InlineNotification kind="error" lowContrast title="比较被拒"
                                    subtitle={`${error}（该区块单独降级）`} />}

      {models.length === 0 ? (
        <p className="pmx-empty">
          还没有模型。先到「模型（高级）」里建一个模型，再回来比较。
        </p>
      ) : (
        <>
          <h3>选择模型（2–{LIMIT} 个，已选 {selected.length}）</h3>
          <div className="pmx-table-wrap">
            <table className="pmx-table" data-testid="model-compare-list">
              <thead>
                <tr><th>选择</th><th>模型</th><th>名称</th><th>状态</th>
                  <th>数据集</th><th>定义哈希</th><th>可复现</th></tr>
              </thead>
              <tbody>
                {models.map((item) => (
                  <tr key={item.model_id}
                      className={selected.includes(item.model_id) ? "pmx-row is-selected" : "pmx-row"}>
                    <td>
                      <input type="checkbox"
                             checked={selected.includes(item.model_id)}
                             disabled={!selected.includes(item.model_id) && selected.length >= LIMIT}
                             onChange={() => toggle(item.model_id)}
                             aria-label={`选择 ${item.model}`} />
                    </td>
                    <td className="pmx-mono">{item.model}</td>
                    <td>{item.name || "—"}</td>
                    <td><Tag type={item.state === "已放行" ? "green" : "cool-gray"} size="sm">
                      {item.state}</Tag></td>
                    <td className="pmx-mono">{item.dataset === "@1" ? "—" : item.dataset}</td>
                    <td className="pmx-mono">{item.definition_hash?.slice(0, 12)}…</td>
                    <td>
                      {item.reproducible
                        ? <Tag type="green" size="sm">是</Tag>
                        : <Tag type="red" size="sm">否</Tag>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="pmx-actions">
            <Button size="sm" disabled={busy || selected.length < 2} onClick={compare}
                    data-testid="model-compare-submit">比较所选模型</Button>
          </div>
        </>
      )}

      {result && (
        <div data-testid="model-compare-result">
          <h3>并列结果</h3>
          {(meta.fit_statistics_note || !meta.fit_statistics_available) && (
            <p className={meta.fit_statistics_available
                          ? (meta.fit_comparable ? "pmx-muted" : "pmx-warn")
                          : "pmx-warn"}
               data-testid="compare-fit-note">
              {meta.fit_statistics_note || "未找到已持久化的拟合统计量，本屏不做模型优劣判定。"}
            </p>
          )}

          {result.models.some((item) => item.fit_statistics.available) && (
            <>
              <h3>拟合统计</h3>
              <div className="pmx-table-wrap">
                <table className="pmx-table" data-testid="compare-fits">
                  <thead>
                    <tr>
                      <th>项</th>
                      {result.models.map((item) => (
                        <th key={item.model_id} className="pmx-mono">{item.model}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {[
                      ["OFV", (stats) => stats.ofv == null ? "未登记" : String(stats.ofv)],
                      ["参数个数", (stats) => stats.n_params == null ? "—" : String(stats.n_params)],
                      ["观测数", (stats) => stats.n_obs == null ? "—" : String(stats.n_obs)],
                      ["方法", (stats) => stats.method || "—"],
                      ["引擎", (stats) => stats.engine_ref || "—"],
                      ["数据集", (stats) => stats.dataset || "—"],
                      ["收敛", (stats) => stats.converged === undefined ? "—" : (stats.converged ? "是" : "否")],
                      ["记录时间", (stats) => stats.recorded_at?.replace("T", " ").slice(0, 19) || "—"],
                    ].map(([label, render]) => (
                      <tr key={label}>
                        <td className="pmx-muted">{label}</td>
                        {result.models.map((item) => (
                          <td key={`${label}-${item.model_id}`} className="pmx-mono">
                            {render(item.fit_statistics)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {result.comparison.delta_ofv?.length > 0 && (
                <p className="pmx-muted" data-testid="compare-delta">
                  {result.comparison.fit_comparable
                    ? "ΔOFV（相对第一个有结果的模型）："
                    : "ΔOFV 不可比："}
                  {result.comparison.delta_ofv.map((item) => (
                    item.delta === null
                      ? `${item.model}（${item.reason}）`
                      : `${item.model}：${item.delta}`
                  )).join("；")}
                </p>
              )}
            </>
          )}

          <div className="pmx-table-wrap">
            <table className="pmx-table">
              <thead>
                <tr>
                  <th>项</th>
                  {result.models.map((item) => (
                    <th key={item.model_id} className="pmx-mono">{item.model}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {[
                  ["名称", (item) => item.name || "—"],
                  ["状态", (item) => item.state],
                  ["作者", (item) => item.author || "—"],
                  ["数据集", (item) => item.dataset],
                  ["定义哈希", (item) => item.definition_hash?.slice(0, 16)],
                  ["结构", (item) => asText(item.structure)],
                  ["协变量", (item) => asText(item.covariates)],
                  ["随机效应", (item) => asText(item.random_effects)],
                  ["可复现", (item) => item.reproducible ? "是" : "否"],
                  ["复现缺项", (item) => (item.missing || []).join(" / ") || "无"],
                  ["关联运行", (item) => String(item.run_count)],
                ].map(([label, render]) => (
                  <tr key={label}>
                    <td className="pmx-muted">{label}</td>
                    {result.models.map((item) => (
                      <td key={`${label}-${item.model_id}`} className="pmx-mono">
                        {render(item)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <h3>参数差异</h3>
          <div className="pmx-table-wrap">
            <table className="pmx-table" data-testid="compare-params">
              <thead>
                <tr>
                  <th>参数</th>
                  {result.models.map((item) => (
                    <th key={item.model_id} className="pmx-mono">{item.model}</th>
                  ))}
                  <th>是否不同</th>
                </tr>
              </thead>
              <tbody>
                {result.parameters.length === 0 && (
                  <tr><td colSpan={result.models.length + 2} className="pmx-muted">
                    这些模型都没有参数。
                  </td></tr>
                )}
                {result.parameters.map((item) => (
                  <tr key={item.name}>
                    <td className="pmx-mono">{item.name}</td>
                    {item.values.map((value, index) => (
                      <td key={`${item.name}-${index}`} className="pmx-mono">
                        {value === null || value === undefined ? "—" : String(value)}
                      </td>
                    ))}
                    <td>
                      {item.changed
                        ? <Tag type="red" size="sm">不同</Tag>
                        : <span className="pmx-muted">相同</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <p className="pmx-muted">
            结构不同：{result.comparison.structure_changed ? "是" : "否"} ·
            数据集不同：{result.comparison.dataset_changed ? "是" : "否"} ·
            协变量不同：{result.comparison.covariates_changed ? "是" : "否"} ·
            变量不同：{result.comparison.variables_changed ? "是" : "否"}
          </p>
        </div>
      )}

      {models.length > 0 && (
        <>
          <h3>登记拟合结果</h3>
          <p className="pmx-muted">
            目标函数值来自引擎输出；本版需**手工登记**（自动回写待接运行域）。
            登记时冻结模型、数据集、引擎与方法——比较时据此判断两个 OFV 能不能直接相减。
          </p>
          <div className="pmx-form" data-testid="fit-record">
            <Select id="fit-model" size="sm" labelText="模型" value={fitModel}
                    onChange={(event) => setFitModel(event.target.value)}>
              {models.map((item) => (
                <SelectItem key={item.model_id} value={item.model_id}
                            text={`${item.model}（${item.name || "—"}）`} />
              ))}
            </Select>
            <TextInput id="fit-ofv" type="number" size="sm" labelText="目标函数值 OFV"
                       value={fitOfv} onChange={(event) => setFitOfv(event.target.value)} />
            <TextInput id="fit-k" type="number" size="sm" labelText="参数个数 k"
                       value={fitK} onChange={(event) => setFitK(event.target.value)} />
            <TextInput id="fit-n" type="number" size="sm" labelText="观测数 n"
                       value={fitN} onChange={(event) => setFitN(event.target.value)} />
            <Select id="fit-method" size="sm" labelText="拟合方法" value={fitMethod}
                    onChange={(event) => setFitMethod(event.target.value)}>
              {["FO", "FOCE", "SAEM", "其他"].map((name) => (
                <SelectItem key={name} value={name} text={name} />
              ))}
            </Select>
            <Checkbox id="fit-converged" labelText="已收敛" checked={fitConverged}
                      onChange={(event, { checked }) => setFitConverged(checked)} />
            <Button size="sm" disabled={busy || !fitModel || !fitOfv || !fitN}
                    onClick={recordFit} data-testid="fit-record-submit">登记</Button>
          </div>
          {fitNotice && <InlineNotification kind="success" lowContrast
                                            title="已登记" subtitle={fitNotice} />}
        </>
      )}
    </section>
  );
}
