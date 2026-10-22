import React, { useState } from "react";
import { Button, InlineNotification, Select, SelectItem, TextInput } from "@carbon/react";
import { authHeaders } from "./api.js";

// 剂量方案模拟：一室模型下比较两个方案，并给出个体间变异下的达标概率。
// 只画引擎真实返回的曲线与数字，不在前端编造任何平滑或外推。
const T_END = 48;
const METRICS = [
  { value: "auc", label: "AUC（0–48 h）" },
  { value: "cmax", label: "峰浓度 Cmax" },
  { value: "trough", label: "谷浓度" },
];

function buildRegimen(name, dose, interval) {
  const doses = [];
  for (let time = 0; time < T_END; time += interval) {
    doses.push({ amount: dose, time });
  }
  return { name, doses, t_end: T_END, points: 121 };
}

function readJson(response) {
  return response.json().then((body) => {
    if (!response.ok) {
      const detail = body?.detail || body?.title || `请求失败（${response.status}）`;
      throw new Error(detail);
    }
    return body;
  });
}

function numberOr(value, fallback) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function Pta({ value }) {
  if (value === null || value === undefined) return <span className="pmx-muted">—</span>;
  return <span className="pmx-mono">{(value * 100).toFixed(1)}%</span>;
}

export default function SimulationView({ projectId }) {
  const [task, setTask] = useState(null);
  const [compartments, setCompartments] = useState("1");
  const [cl, setCl] = useState("2.8");
  const [v1, setV1] = useState("35");
  const [v2, setV2] = useState("20");
  const [q, setQ] = useState("3");
  const [doseA, setDoseA] = useState("300");
  const [intervalA, setIntervalA] = useState("12");
  const [doseB, setDoseB] = useState("300");
  const [intervalB, setIntervalB] = useState("24");
  const [metric, setMetric] = useState("auc");
  const [low, setLow] = useState("100");
  const [high, setHigh] = useState("400");
  const [winLow, setWinLow] = useState("");
  const [winHigh, setWinHigh] = useState("");
  const [rows, setRows] = useState(null);
  const [meta, setMeta] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [report, setReport] = useState(null);
  const [reportError, setReportError] = useState(null);

  async function draftReport() {
    setReport(null);
    setReportError(null);
    try {
      const body = await fetch("/api/v1/rep/reports/from-run", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ run_id: task.id }),
      }).then(readJson);
      setReport(body.data.report_id);
    } catch (err) {
      // QG5 未放行时如实显示原因：报告不是点一下就能出的
      setReportError(err.message);
    }
  }

  async function run() {
    setBusy(true);
    setError(null);
    try {
      const target = { metric };
      if (low !== "") target.min = numberOr(low, 0);
      if (high !== "") target.max = numberOr(high, 0);
      const payload = {
        project_id: projectId,
        task_type: "模型模拟",
        engine_code: "MODEL",
        priority: "生产",
        params: {
          model: {
            v1: numberOr(v1, 35),
            cl: numberOr(cl, 2.8),
            ...(compartments === "2"
              ? { compartments: 2, v2: numberOr(v2, 20), q: numberOr(q, 3) }
              : {}),
          },
          regimens: [
            buildRegimen(`${doseA} mg 每 ${intervalA} h`, numberOr(doseA, 300), Math.max(1, numberOr(intervalA, 12))),
            buildRegimen(`${doseB} mg 每 ${intervalB} h`, numberOr(doseB, 300), Math.max(1, numberOr(intervalB, 24))),
          ],
          simulation: {
            subjects: 200,
            seed: 42,
            omega: { cl: 0.3, v1: 0.2 },
            target,
            ...(winLow !== "" && winHigh !== ""
              ? { window: { min: numberOr(winLow, 0), max: numberOr(winHigh, 1) } }
              : {}),
          },
        },
      };
      const submitted = await fetch("/api/v1/run/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify(payload),
      }).then(readJson);
      const taskId = submitted.data.task_id;
      // 提交 → 立即执行指定任务：结果落库、可在「算过的结果」里追溯
      const body = await fetch(`/api/v1/run/tasks/${encodeURIComponent(taskId)}/execute`, {
        method: "POST",
        headers: { ...authHeaders() },
      }).then(readJson);
      if (body.data.status !== "完成") {
        throw new Error(body.data.failure || "引擎返回失败");
      }
      setTask({ id: taskId, status: body.data.status });
      setRows(body.data.result.regimens);
      setMeta({ model: body.data.result.model, engine: body.data.engine || "MODEL@1.0.0" });
    } catch (err) {
      setError(err.message);
      setRows(null);
    } finally {
      setBusy(false);
    }
  }

  const curves = rows || [];
  const maxConc = Math.max(...curves.flatMap((row) => row.curve?.central || [0]), 1);
  const width = 700;
  const height = 220;
  const pad = { left: 46, right: 14, top: 12, bottom: 26 };
  const x = (t) => pad.left + (t / T_END) * (width - pad.left - pad.right);
  const y = (c) => pad.top + (1 - c / maxConc) * (height - pad.top - pad.bottom);
  const colors = ["#0f62fe", "#198038"];

  return (
    <section className="pmx-section" data-testid="sim-view">
      <div className="pmx-section__head">
        <h2>剂量方案模拟</h2>
        <span className="pmx-muted">
          {compartments === "2" ? "二室模型（仅静脉）" : "一室模型"} · 个体间变异对数正态 · 200 个个体
        </span>
      </div>
      <p className="pmx-muted">
        比较两个给药方案的暴露，并估计有多大比例的人落在目标区间内。
        结果是决策支持，不构成用药建议；变异只作用在清除率与分布容积上。
      </p>

      <div className="pmx-sim__form">
        <Select id="sim-compartments" labelText="房室模型" value={compartments}
                onChange={(event) => setCompartments(event.target.value)}
                data-testid="sim-compartments">
          <SelectItem value="1" text="一室（静脉/口服）" />
          <SelectItem value="2" text="二室（仅静脉推注/输注）" />
        </Select>
        <TextInput id="sim-cl" labelText="清除率 CL（L/h）" value={cl}
                   onChange={(event) => setCl(event.target.value)} />
        <TextInput id="sim-v1" labelText="中央室容积 V1（L）" value={v1}
                   onChange={(event) => setV1(event.target.value)} />
        {compartments === "2" && (
          <>
            <TextInput id="sim-v2" labelText="周边室容积 V2（L）" value={v2}
                       onChange={(event) => setV2(event.target.value)} />
            <TextInput id="sim-q" labelText="室间清除率 Q（L/h）" value={q}
                       onChange={(event) => setQ(event.target.value)} />
          </>
        )}
        <TextInput id="sim-dose-a" labelText="方案 A 剂量（mg）" value={doseA}
                   onChange={(event) => setDoseA(event.target.value)} />
        <TextInput id="sim-interval-a" labelText="方案 A 间隔（h）" value={intervalA}
                   onChange={(event) => setIntervalA(event.target.value)} />
        <TextInput id="sim-dose-b" labelText="方案 B 剂量（mg）" value={doseB}
                   onChange={(event) => setDoseB(event.target.value)} />
        <TextInput id="sim-interval-b" labelText="方案 B 间隔（h）" value={intervalB}
                   onChange={(event) => setIntervalB(event.target.value)} />
        <Select id="sim-metric" labelText="达标指标" value={metric}
                onChange={(event) => setMetric(event.target.value)}>
          {METRICS.map((item) => <SelectItem key={item.value} value={item.value} text={item.label} />)}
        </Select>
        <TextInput id="sim-low" labelText="目标下限" value={low}
                   onChange={(event) => setLow(event.target.value)} />
        <TextInput id="sim-high" labelText="目标上限" value={high}
                   onChange={(event) => setHigh(event.target.value)} />
        <TextInput id="sim-win-low" labelText="浓度窗下限（可留空）" value={winLow}
                   onChange={(event) => setWinLow(event.target.value)} />
        <TextInput id="sim-win-high" labelText="浓度窗上限（可留空）" value={winHigh}
                   onChange={(event) => setWinHigh(event.target.value)} />
      </div>

      <div className="pmx-actions">
        <Button size="sm" disabled={busy} data-testid="sim-run" onClick={run}>
          {busy ? "模拟中…" : "比较并模拟"}
        </Button>
        {task && (
          <Button kind="tertiary" size="sm" data-testid="sim-report" onClick={draftReport}>
            起草报告草稿
          </Button>
        )}
      </div>

      {report && (
        <InlineNotification kind="success" lowContrast title="报告草稿已生成"
                            subtitle={`${report}（可在「报告」里查看）`} />
      )}
      {reportError && (
        <InlineNotification kind="error" lowContrast title="还不能起草报告"
                            subtitle={reportError} />
      )}

      {error && <InlineNotification kind="error" lowContrast title="模拟被拒" subtitle={error} />}

      {task && (
        <p className="pmx-muted pmx-sim__task" data-testid="sim-task">
          运行 {task.id}（{task.status}）：结果已落库，可在「算过的结果」里追溯。
        </p>
      )}

      {!rows && !error && (
        <p className="pmx-empty" data-testid="sim-empty">
          还没有结果。填好两个方案与目标区间，点「比较并模拟」。
        </p>
      )}

      {rows && (
        <>
          <div className="pmx-table-wrap">
            <table className="pmx-table" data-testid="sim-table">
              <thead>
                <tr><th>方案</th><th>给药次数</th><th>Cmax</th><th>AUC</th>
                    <th>谷浓度</th>
                    {rows[0]?.t_in_range !== undefined && <th>窗内时间</th>}
                    <th>达标概率</th></tr>
              </thead>
              <tbody>
                {rows.map((row, index) => (
                  <tr key={row.name} className="pmx-row">
                    <td>
                      <span className="pmx-sim__swatch" style={{ background: colors[index] }} />
                      {row.name}
                    </td>
                    <td className="pmx-mono">{row.doses}</td>
                    <td className="pmx-mono">{row.cmax.toFixed(2)}</td>
                    <td className="pmx-mono">
                      {row.auc.toFixed(1)}
                      <div className="pmx-muted">
                        P05–P95 {row.simulation.p05.auc.toFixed(1)}–{row.simulation.p95.auc.toFixed(1)}
                      </div>
                    </td>
                    <td className="pmx-mono">{row.trough.toFixed(3)}</td>
                    {row.t_in_range !== undefined && (
                      <td className="pmx-mono">{(row.t_in_range * 100).toFixed(1)}%</td>
                    )}
                    <td data-testid="sim-pta"><Pta value={row.simulation.pta} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <svg className="pmx-sim__chart" data-testid="sim-chart" viewBox={`0 0 ${width} ${height}`}
               role="img" aria-label="两个给药方案的浓度-时间曲线">
            <line x1={pad.left} y1={height - pad.bottom} x2={width - pad.right}
                  y2={height - pad.bottom} stroke="#c6c6c6" />
            <line x1={pad.left} y1={pad.top} x2={pad.left} y2={height - pad.bottom}
                  stroke="#c6c6c6" />
            {[0, 12, 24, 36, 48].map((tick) => (
              <g key={tick}>
                <line x1={x(tick)} y1={height - pad.bottom} x2={x(tick)}
                      y2={height - pad.bottom + 4} stroke="#8d8d8d" />
                <text x={x(tick)} y={height - 8} fontSize="11" fill="#525252"
                      textAnchor="middle">{tick}</text>
              </g>
            ))}
            <text x={pad.left - 8} y={y(maxConc)} fontSize="11" fill="#525252"
                  textAnchor="end">{maxConc.toFixed(1)}</text>
            <text x={pad.left - 8} y={height - pad.bottom} fontSize="11" fill="#525252"
                  textAnchor="end">0</text>
            {curves.map((row, index) => (
              <polyline key={row.name} fill="none" stroke={colors[index]} strokeWidth="2"
                        points={row.curve.times.map((t, i) => `${x(t)},${y(row.curve.central[i])}`).join(" ")} />
            ))}
            <text x={width - pad.right} y={10} fontSize="11" fill="#525252"
                  textAnchor="end">时间（h）</text>
          </svg>

          <p className="pmx-muted">
            模型：{compartments === "2" ? "二室" : "一室"}（参数取上方输入，不另做拟合）；变异：CL 30%、V 20%（对数正态）；
            引擎 {meta?.engine}。达标概率是个体指标落在目标区间内的比例；「窗内时间」是浓度落在浓度窗内的时间占比（1000 点密采样近似）。
          </p>
        </>
      )}
    </section>
  );
}
