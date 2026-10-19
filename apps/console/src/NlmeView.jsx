import React, { useState } from "react";
import {
  Button,
  InlineNotification,
  NumberInput,
  Select,
  SelectItem,
  TextInput,
} from "@carbon/react";

const DEV_USER = "admin";

// 第三屏：群体拟合（NLME / ANA-03）
// 取数据集 → 按受试者分组 → 调 C++ 内核拟合 CL。
// 只读 + 一次计算调用：不在本屏改数据、不落库。
export default function NlmeView({ projectId }) {
  const [dataset, setDataset] = useState("DS-PC-DEMO@1");
  const [dose, setDose] = useState(100);
  const [v, setV] = useState(10);
  const [omega, setOmega] = useState(0.2);
  const [sigma, setSigma] = useState(0.1);
  const [laplace, setLaplace] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const [code, version] = dataset.split("@");
      const previewRes = await fetch(`/api/v1/dat/datasets/${code}/preview`, {
        method: "POST",
        headers: { "X-User-Id": DEV_USER, "Content-Type": "application/json" },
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
        headers: { "X-User-Id": DEV_USER, "Content-Type": "application/json" },
        body: JSON.stringify({
          subjects,
          laplace,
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
        </p>
      </section>

      {error && (
        <InlineNotification kind="error" lowContrast title="拟合失败"
                            subtitle={`${error}（该区块单独降级）`} />
      )}

      {result && (
        <section className="pmx-section">
          <h2>拟合结果</h2>
          <dl className="pmx-stats">
            <div>
              <dt>CL (L/h)</dt>
              <dd className="pmx-mono">{result.cl.toFixed(4)}</dd>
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
        </section>
      )}
    </div>
  );
}
