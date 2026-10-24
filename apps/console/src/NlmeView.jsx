import React, { useEffect, useState } from "react";
import { authHeaders } from "./api.js";
import {
  Button,
  InlineNotification,
  NumberInput,
  Select,
  SelectItem,
  TextInput,
} from "@carbon/react";


// 第三屏：群体拟合（NLME / ANA-03）
// 取数据集 → 按受试者分组 → 调 C++ 内核拟合 CL。
// 只读 + 一次计算调用：不在本屏改数据、不落库。
// 残差图：内联 SVG，不引图表库（与运行页同一做法）。
// 画的是 CWRES：±2 是常用参考带，超过 ±6 的点会被标红——先查点，不要直接删。
function ResidualPlot({ points, xKey, title, ariaLabel }) {
  if (!points || points.length === 0) return null;
  const width = 360;
  const height = 200;
  const pad = 34;
  const xValues = points.map((point) => point[xKey]).filter(Number.isFinite);
  const xMin = Math.min(...xValues);
  const xMax = Math.max(...xValues);
  const span = xMax - xMin || 1;
  const limit = Math.max(3, Math.ceil(Math.max(...points.map((point) => Math.abs(point.cwres))) + 0.5));
  const xScale = (value) => pad + ((value - xMin) / span) * (width - pad * 2);
  const yScale = (value) => height - pad - ((value + limit) / (2 * limit)) * (height - pad * 2);

  return (
    <figure className="pmx-chart">
      <figcaption>{title}</figcaption>
      <svg width={width} height={height} role="img" aria-label={ariaLabel}>
        <rect x={pad} y={pad} width={width - pad * 2} height={height - pad * 2}
              fill="none" stroke="var(--cds-border-subtle, #e0e0e0)" />
        {[2, -2].map((value) => (
          <line key={value} x1={pad} y1={yScale(value)} x2={width - pad} y2={yScale(value)}
                stroke="#8d8d8d" strokeDasharray="4 3" />
        ))}
        <line x1={pad} y1={yScale(0)} x2={width - pad} y2={yScale(0)} stroke="#525252" />
        {points.map((point, index) => (
          <circle key={index} cx={xScale(point[xKey])} cy={yScale(point.cwres)} r={2.5}
                  fill={Math.abs(point.cwres) > 6 ? "#da1e28" : "#0f62fe"} />
        ))}
        {[limit, 0, -limit].map((value) => (
          <text key={value} x={pad - 4} y={yScale(value) + 3} fontSize="9" fill="#6f6f6f"
                textAnchor="end">{value}</text>
        ))}
        <text x={pad} y={height - 12} fontSize="9" fill="#6f6f6f" textAnchor="middle">
          {xMin.toFixed(1)}
        </text>
        <text x={width - pad} y={height - 12} fontSize="9" fill="#6f6f6f" textAnchor="middle">
          {xMax.toFixed(1)}
        </text>
      </svg>
    </figure>
  );
}


export default function NlmeView({ projectId }) {
  const [dataset, setDataset] = useState("DS-PC-DEMO@1");
  const [dose, setDose] = useState(100);
  const [v, setV] = useState(10);
  const [omega, setOmega] = useState(0.2);
  const [sigma, setSigma] = useState(0.1);
  const [laplace, setLaplace] = useState(false);
  const [models, setModels] = useState([]);
  const [modelId, setModelId] = useState("");
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  // 可选：把这次拟合挂到某个模型上。挂上之后拟合结果会自动登记，
  // 模型比较屏不必再手工录 OFV。没有模型读权限时安静地不显示。
  useEffect(() => {
    if (!projectId) return;
    fetch(`/api/v1/mod/models?project_id=${encodeURIComponent(projectId)}`,
          { headers: authHeaders() })
      .then((res) => (res.ok ? res.json() : { data: [] }))
      .then((body) => setModels(body.data || []))
      .catch(() => setModels([]));
  }, [projectId]);

  const run = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const [code, version] = dataset.split("@");
      const previewRes = await fetch(`/api/v1/dat/datasets/${code}/preview`, {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ project_id: projectId, version: Number(version || 1) }),
      });
      const previewBody = await previewRes.json();
      if (!previewRes.ok) throw new Error(`${previewBody.code || ""} ${previewBody.detail || ""}`);

      const rows = previewBody.data.rows || [];
      const grouped = new Map();
      rows.forEach((row) => {
        const id = String(row.USUBJID ?? "S1");
        const t = Number(row.TIME);
        const c = Number(row.CONC);
        if (!Number.isFinite(t) || !Number.isFinite(c)) return;
        if (!grouped.has(id)) grouped.set(id, { times: [], obs: [] });
        grouped.get(id).times.push(t);
        grouped.get(id).obs.push(c);
      });
      const subjects = [...grouped.entries()].map(([id, s]) => ({ ...s, dose: Number(dose) }));
      if (subjects.length === 0) throw new Error("数据集里没有可用的 TIME/CONC 列");

      const res = await fetch("/api/v1/ana/nlme/fit", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          subjects,
          laplace,
          // 带上模型上下文：服务端会把本次 OFV 自动登记成拟合结果
          project_id: projectId,
          model: modelId || "",
          dataset_code: code,
          dataset_version: Number(version || 1),
          config: { v: Number(v), dose: Number(dose), route: "iv",
                    sigma_prop: Number(sigma), sigma_add: 0, omega_cl: Number(omega),
                    lower: 0.1, upper: 20 },
        }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setResult({ ...body.data, subjectCount: subjects.length, rows: rows.length });
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="pmx-nlme">
      <section className="pmx-section">
        <h2>群体拟合（NLME）</h2>
        <div className="pmx-form">
          <TextInput id="nlme-dataset" size="sm" labelText="数据集（代码@版本）"
                     value={dataset} onChange={(e) => setDataset(e.target.value)} />
          {models.length > 0 && (
            <Select id="nlme-model" size="sm" labelText="关联模型（可选，用于模型比较）"
                    value={modelId} onChange={(e) => setModelId(e.target.value)}>
              <SelectItem value="" text="不关联（只算不登记）" />
              {models.map((item) => (
                <SelectItem key={item.model_id} value={item.model_id}
                            text={`${item.model}（${item.name || "—"}）`} />
              ))}
            </Select>
          )}
          <NumberInput id="nlme-dose" size="sm" label="剂量" value={dose}
                       onChange={(_, { value }) => setDose(value)} min={1} />
          <NumberInput id="nlme-v" size="sm" label="分布容积 V (L)" value={v}
                       onChange={(_, { value }) => setV(value)} min={0.1} step={1} />
          <NumberInput id="nlme-omega" size="sm" label="个体间变异 ω" value={omega}
                       onChange={(_, { value }) => setOmega(value)} min={0.001} step={0.01} />
          <NumberInput id="nlme-sigma" size="sm" label="残差 σ（比例）" value={sigma}
                       onChange={(_, { value }) => setSigma(value)} min={0.001} step={0.01} />
          <Select id="nlme-method" size="sm" labelText="估计口径" value={laplace ? "foce" : "fo"}
                  onChange={(e) => setLaplace(e.target.value === "foce")}>
            <SelectItem value="fo" text="FO（已验证，默认）" />
            <SelectItem value="foce" text="FOCE（实验性，未对照参考实现）" />
          </Select>
          <Button size="sm" disabled={busy} onClick={run}>
            {busy ? "拟合中…" : "运行拟合"}
          </Button>
        </div>
        <p className="pmx-muted">
          当前只拟合 CL（V 固定为输入值）。默认 FO 口径的恢复性研究结果：偏差 +1.00%、RMSE 10.3%、
          96% 落在 ±20% 内。FOCE 未经参考实现对照，结果会被标记为实验性。
          CL 后面的 ± 是渐近标准误（来自 OFV 在该点的曲率），受试者少于 10 人时偏小。
        </p>
      </section>

      {error && (
        <InlineNotification kind="error" lowContrast title="拟合失败"
                            subtitle={`${error}（该区块单独降级）`} />
      )}

      {result && (
        <section className="pmx-section">
          <h2>拟合结果</h2>
          {result.fit_recorded && (
            <InlineNotification kind="success" lowContrast title="已自动登记拟合结果"
                                subtitle={`${result.fit_id || ""} 已写入拟合结果，可在「模型比较」中直接使用。`} />
          )}
          {result.fit_recorded === false && (
            <InlineNotification kind="warning" lowContrast title="拟合结果未登记"
                                subtitle={result.fit_error || "未知原因"} />
          )}
          <dl className="pmx-stats">
            <div>
              <dt>CL (L/h)</dt>
              <dd className="pmx-mono">
                {result.cl.toFixed(4)}
                {typeof result.cl_se === "number" && (
                  <span className="pmx-muted">
                    {" "}± {result.cl_se.toFixed(3)}（RSE {result.cl_rse.toFixed(1)}%）
                  </span>
                )}
              </dd>
            </div>
            <div>
              <dt>OFV</dt>
              <dd className="pmx-mono">{result.ofv.toFixed(2)}</dd>
            </div>
            <div>
              <dt>受试者 / 观测行</dt>
              <dd className="pmx-mono">{result.subjectCount} / {result.rows}</dd>
            </div>
            <div>
              <dt>收敛</dt>
              <dd className="pmx-mono">
                {result.converged ? "是" : "否"}{result.all_inner_converged ? "" : "（个体未全收敛）"}
              </dd>
            </div>
          </dl>
          <ul className="pmx-list">
            {result.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
            {result.experimental && (
              <li><strong>本次使用了实验性 FOCE 口径，结果不得直接用于决策。</strong></li>
            )}
          </ul>

          {result.residuals?.available && (
            <div className="pmx-residuals">
              <h3>残差诊断</h3>
              <p className="pmx-muted">
                n = {result.residuals.n_obs} · 均值 {result.residuals.mean.toFixed(2)} ·
                标准差 {result.residuals.sd.toFixed(2)} · 离群 {result.residuals.n_outliers} 个
                （|CWRES| &gt; 6 标红；正确设定下应近似 N(0, 1)）
              </p>
              <div className="pmx-charts">
                <ResidualPlot points={result.residuals.points} xKey="time"
                              title="残差 vs 时间（CWRES）" ariaLabel="条件加权残差随时间分布" />
                <ResidualPlot points={result.residuals.points} xKey="pred"
                              title="残差 vs 个体预测（CWRES）" ariaLabel="条件加权残差随个体预测分布" />
              </div>
              <ul className="pmx-list">
                {(result.residuals.notes || []).map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            </div>
          )}
          {result.residuals && !result.residuals.available && (
            <p className="pmx-muted">
              残差没有算出来：{(result.residuals.notes || ["原因未知"]).join("；")}
            </p>
          )}
        </section>
      )}
    </div>
  );
}
