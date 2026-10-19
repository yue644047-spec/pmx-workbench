import React, { useEffect, useState } from "react";
import { InlineLoading, InlineNotification, Tag } from "@carbon/react";
import { friendlyError, friendlyDetail } from "./messages.js";

const DEV_USER = "admin";

// 运行列表 + GOF 诊断图。
// 图用内联 SVG 画（不引图表库）：点数少、样式可控、不增加包体。
// 空态必须说明"为什么没有图"，而不是画一条假线。
function Scatter({ points, summary }) {
  if (!points.length) return null;
  const values = points.flatMap((point) => [point.dv, point.pred]).filter(Number.isFinite);
  const max = Math.max(...values) * 1.1;
  const size = 320;
  const pad = 28;
  const scale = (value) => pad + (value / max) * (size - pad * 2);

  return (
    <svg width={size} height={size} role="img" aria-label="观测值与预测值散点图"
         className="pmx-scatter">
      <rect x={pad} y={pad} width={size - pad * 2} height={size - pad * 2}
            fill="none" stroke="#c6c6c6" />
      <line x1={pad} y1={size - pad} x2={size - pad} y2={pad}
            stroke="#8d8d8d" strokeDasharray="4 3" />
      {points.map((point, index) => (
        <circle key={index} cx={scale(point.dv)} cy={size - scale(point.pred)} r={3}
                fill="#0f62fe" />
      ))}
      <text x={pad} y={size - 8} fontSize="10" fill="#525252">观测值 DV</text>
      <text x={8} y={pad - 10} fontSize="10" fill="#525252">预测值 PRED</text>
      {summary && (
        <text x={size - pad} y={16} fontSize="10" fill="#525252" textAnchor="end">
          R²={summary.r2?.toFixed(4)} n={summary.n}
        </text>
      )}
    </svg>
  );
}

export default function RunView({ projectId }) {
  const [runs, setRuns] = useState(null);
  const [current, setCurrent] = useState("");
  const [diag, setDiag] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!projectId) return;
    fetch(`/api/v1/run/runs?project_id=${encodeURIComponent(projectId)}`,
          { headers: { "X-User-Id": DEV_USER } })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(`${body.code || res.status}：${friendlyDetail(body.detail) || res.statusText}`);
        return body;
      })
      .then((body) => {
        setRuns(body.data);
        setCurrent((prev) => prev || body.data[0]?.task_id || "");
      })
      .catch((err) => setError(err.message));
  }, [projectId]);

  useEffect(() => {
    if (!current) return;
    fetch(`/api/v1/run/tasks/${encodeURIComponent(current)}/diagnostics`,
          { headers: { "X-User-Id": DEV_USER } })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        return body;
      })
      .then((body) => setDiag(body))
      .catch((err) => setError(err.message));
  }, [current]);

  if (error) {
    return <InlineNotification kind="error" lowContrast title="读取运行失败"
                               subtitle={`${error}（本区块单独降级）`} />;
  }
  if (!runs) return <div className="pmx-loading"><InlineLoading description="读取运行…" /></div>;
  if (runs.length === 0) {
    return (
      <section className="pmx-section">
        <h2>运行</h2>
        <p className="pmx-empty">
          还没有运行记录。去「导入新数据 / 文档」走一次执行，系统会自动登记一次运行。
        </p>
      </section>
    );
  }

  return (
    <>
      <section className="pmx-section">
        <h2>运行（{runs.length}）</h2>
        <table className="pmx-table">
          <thead>
            <tr><th>运行</th><th>类型</th><th>引擎</th><th>数据集</th><th>状态</th>
                <th>提交人</th><th>时间</th><th>选择</th></tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <tr key={run.task_id}
                  className={run.task_id === current ? "pmx-row is-selected" : "pmx-row"}>
                <td className="pmx-mono">{run.task_id}</td>
                <td>{run.task_type}</td>
                <td className="pmx-mono">{run.engine}</td>
                <td className="pmx-mono">{run.dataset}</td>
                <td><Tag type={run.status === "完成" ? "green" : "cool-gray"} size="sm">{run.status}</Tag></td>
                <td>{run.submitted_by}</td>
                <td className="pmx-mono">{run.created_at?.replace("T", " ").slice(0, 19)}</td>
                <td>
                  <button type="button" className="pmx-ws__chip"
                          onClick={() => setCurrent(run.task_id)}>
                    {run.task_id === current ? "已选择" : "看诊断"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="pmx-section">
        <h2>诊断（{current}）</h2>
        {!diag && <InlineLoading description="读取诊断…" />}
        {diag && (diag.data.points || []).length === 0 && (
          <p className="pmx-empty">
            这次运行没有可画的诊断点：{diag.meta?.reason || "原因未记录"}。
            <br />系统不会用假数据凑一张图。
          </p>
        )}
        {diag && (diag.data.points || []).length > 0 && (
          <>
            <p className="pmx-muted">
              观测值对预测值（{diag.data.metric}）。虚线是 y=x，点越贴近说明拟合越好。
            </p>
            <Scatter points={diag.data.points} summary={diag.data.summary} />
            {diag.data.summary && (
              <dl className="pmx-kv">
                <dt>点数</dt><dd className="pmx-mono">{diag.data.summary.n}</dd>
                <dt>R²</dt><dd className="pmx-mono">{diag.data.summary.r2?.toFixed(6)}</dd>
                <dt>平均残差</dt>
                <dd className="pmx-mono">{diag.data.summary.mean_residual?.toExponential(2)}</dd>
              </dl>
            )}
          </>
        )}
      </section>
    </>
  );
}
