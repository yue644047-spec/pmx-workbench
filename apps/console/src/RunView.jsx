import React, { useCallback, useEffect, useState } from "react";
import { Button, InlineLoading, InlineNotification, Select, SelectItem, Tag, TextArea, TextInput } from "@carbon/react";
import { friendlyDetail } from "./messages.js";
import { authHeaders } from "./api.js";


// 运行列表 + 诊断图 + 运行日志 + 取消/重跑。
// 图用内联 SVG 画（不引图表库）：点数少、样式可控、不增加包体。
// 空态必须说明"为什么没有图/没有日志"，而不是画一条假线。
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

const STATUS_TAG = {
  完成: "green",
  运行中: "blue",
  排队中: "cool-gray",
  失败: "red",
  已取消: "magenta",
};

function seconds_text(value) {
  if (value === null || value === undefined) return "—";
  if (value < 60) return `${value.toFixed(1)} 秒`;
  if (value < 3600) return `${Math.floor(value / 60)} 分 ${Math.round(value % 60)} 秒`;
  return `${(value / 3600).toFixed(1)} 小时`;
}

function elapsed_text(run) {
  if (run.elapsed_seconds !== null && run.elapsed_seconds !== undefined) {
    return seconds_text(run.elapsed_seconds);
  }
  // 取消/失败的排队任务从来没开始跑过：写「未开始」比一个破折号诚实，
  // 否则看的人会以为是数据没读到。
  if (!run.started_at && (run.status === "已取消" || run.status === "失败")) return "未开始";
  return "—";
}

// 结果概览：不同引擎返回的字段不同，这里只挑人一眼能看懂的摘要，
// 完整结果留在「运行诊断」与任务详情里，不在这里堆 JSON。
function result_summary(result) {
  if (!result) return "";
  if (Array.isArray(result.regimens)) {
    return `结果：${result.regimens.length} 个方案比较`;
  }
  if (Array.isArray(result.subjects)) {
    return `结果：${result.subjects.length} 个个体的参数`;
  }
  if (result.cl !== undefined) {
    return `结果：CL ${Number(result.cl).toFixed(3)} L/h · OFV ${Number(result.ofv).toFixed(1)}`;
  }
  if (result.fraction_absorbed !== undefined) {
    return `结果：吸收分数 ${(result.fraction_absorbed * 100).toFixed(1)}%`;
  }
  const keys = Object.keys(result);
  return keys.length ? `结果字段：${keys.slice(0, 4).join("、")}` : "";
}

function read_json(response) {  return response.json().then((body) => {
    if (!response.ok) {
      throw new Error(`${body.code || response.status}：${friendlyDetail(body.detail) || response.statusText}`);
    }
    return body;
  });
}

export default function RunView({ projectId }) {
  const [runs, setRuns] = useState(null);
  const [current, setCurrent] = useState("");
  const [diag, setDiag] = useState(null);
  const [events, setEvents] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [cancelFor, setCancelFor] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  // 取消/重跑之后诊断与日志都会变，但 current 没变——用它强制重取一次
  const [refresh, setRefresh] = useState(0);

  const load_runs = useCallback(() => {
    if (!projectId) return;
    fetch(`/api/v1/run/runs?project_id=${encodeURIComponent(projectId)}`,
          { headers: authHeaders() })
      .then(read_json)
      .then((body) => {
        setRuns(body.data);
        setError(null);
        setCurrent((prev) => {
          if (prev && body.data.some((run) => run.task_id === prev)) return prev;
          return body.data[0]?.task_id || "";
        });
      })
      .catch((err) => setError(err.message));
  }, [projectId]);

  useEffect(() => { load_runs(); }, [load_runs]);

  useEffect(() => {
    if (!current) {
      setDiag(null);
      setEvents(null);
      return;
    }
    let alive = true;
    fetch(`/api/v1/run/tasks/${encodeURIComponent(current)}/diagnostics`,
          { headers: authHeaders() })
      .then(read_json)
      .then((body) => { if (alive) setDiag(body); })
      .catch((err) => { if (alive) setDiag({ data: { points: [] }, meta: { reason: err.message } }); });
    fetch(`/api/v1/run/tasks/${encodeURIComponent(current)}/events`,
          { headers: authHeaders() })
      .then(read_json)
      .then((body) => { if (alive) setEvents(body); })
      .catch((err) => { if (alive) setEvents({ data: [], meta: { reason: err.message } }); });
    return () => { alive = false; };
  }, [current, refresh]);

  async function dispatch_queue() {
    setBusy(true);
    setNotice(null);
    try {
      const response = await fetch("/api/v1/run/queue/dispatch", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ limit: 5 }),
      });
      const parsed = await read_json(response);
      const done = parsed.data || [];
      setNotice({
        kind: "success",
        text: done.length
          ? `本轮执行 ${done.length} 条：` + done.map((item) => `${item.task_id}（${item.status}）`).join("、")
          : "队列为空：没有可执行的排队任务",
      });
      setRefresh((value) => value + 1);
      load_runs();
    } catch (err) {
      setNotice({ kind: "error", text: err.message });
    } finally {
      setBusy(false);
    }
  }

  async function act(path, body) {
    setBusy(true);
    setNotice(null);
    try {
      const response = await fetch(`/api/v1/run/tasks/${encodeURIComponent(current)}/${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: body ? JSON.stringify(body) : undefined,
      });
      const parsed = await read_json(response);
      setNotice({ kind: "success", text: parsed.data?.note || (path === "cancel" ? "已取消" : "已重跑，新的运行已入队") });
      setCancelFor("");
      setReason("");
      if (path === "retry" && parsed.data?.task_id) setCurrent(parsed.data.task_id);
      setRefresh((value) => value + 1);
      load_runs();
    } catch (err) {
      setNotice({ kind: "error", text: err.message });
    } finally {
      setBusy(false);
    }
  }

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

  const selected = runs.find((run) => run.task_id === current);
  const can_cancel = selected && (selected.status === "排队中" || selected.status === "运行中");
  const can_retry = selected && (selected.status === "失败" || selected.status === "已取消");

  return (
    <>
      <section className="pmx-section" data-testid="run-list">
        <div className="pmx-section__head">
          <h2>运行（{runs.length}）</h2>
          <div className="pmx-inline">
            <span className="pmx-muted">
              {runs.filter((run) => run.status === "运行中").length} 个在跑 ·{" "}
              {runs.filter((run) => run.status === "排队中").length} 个排队
            </span>
            <Button kind="ghost" size="sm" disabled={busy}
                    data-testid="run-dispatch" onClick={dispatch_queue}>
              执行队列
            </Button>
          </div>
        </div>
        <p className="pmx-muted">
          「尝试」是同一份输入跑的第几次：重跑会新建一次尝试，原记录不动，方便对比两次结果。
        </p>
        <table className="pmx-table">
          <thead>
            <tr><th>运行</th><th>类型</th><th>状态</th><th>尝试</th><th>用时</th>
                <th>提交人</th><th>时间</th><th>选择</th></tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <tr key={run.task_id}
                  className={run.task_id === current ? "pmx-row is-selected" : "pmx-row"}>
                <td className="pmx-mono">
                  {run.task_id}
                  {run.retry_of && (
                    <div className="pmx-muted">重跑自 {run.retry_of}</div>
                  )}
                </td>
                <td>{run.task_type}</td>
                <td>
                  <Tag type={STATUS_TAG[run.status] || "cool-gray"} size="sm">{run.status}</Tag>
                  {run.status === "排队中" && run.queue_position && (
                    <div className="pmx-muted">队列第 {run.queue_position} 位</div>
                  )}
                  {run.status === "已取消" && run.cancel_reason && (
                    <div className="pmx-muted">原因：{run.cancel_reason}</div>
                  )}
                  {run.status === "失败" && run.failure && (
                    <div className="pmx-warn" title={run.failure}>
                      失败原因：{run.failure.slice(0, 60)}
                      {run.failure.length > 60 ? "…" : ""}
                    </div>
                  )}
                  {run.status === "完成" && result_summary(run.result) && (
                    <div className="pmx-muted">{result_summary(run.result)}</div>
                  )}
                </td>
                <td className="pmx-mono">第 {run.attempt || 1} 次</td>
                <td className="pmx-mono">{elapsed_text(run)}</td>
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

      <section className="pmx-section" data-testid="run-actions">
        <div className="pmx-section__head">
          <h2>操作（{current}）</h2>
          {selected?.status && <Tag type={STATUS_TAG[selected.status] || "cool-gray"} size="sm">{selected.status}</Tag>}
        </div>

        {notice && (
          <InlineNotification kind={notice.kind === "error" ? "error" : "success"}
                              lowContrast title={notice.kind === "error" ? "操作被拒" : "已执行"}
                              subtitle={notice.text} />
        )}

        {!can_cancel && !can_retry && (
          <p className="pmx-empty">
            这次运行已经结束（{selected?.status}），没有可执行的操作。
            要比对结果请看下面的诊断与日志；要再跑一遍请新建任务。
          </p>
        )}

        {can_cancel && cancelFor !== current && (
          <div className="pmx-inline">
            <Button kind="danger--tertiary" size="sm" disabled={busy}
                    data-testid="run-cancel"
                    onClick={() => { setCancelFor(current); setNotice(null); }}>
              取消这次运行
            </Button>
            <span className="pmx-muted">
              取消 = 标记终态并释放并发配额。本版不中止外部进程（引擎任务提交时已同步执行完）。
            </span>
          </div>
        )}

        {can_cancel && cancelFor === current && (
          <div className="pmx-form">
            <TextArea id="cancel-reason" labelText="取消原因（必填，会写进审计）"
                      data-testid="run-cancel-reason"
                      value={reason} rows={2}
                      onChange={(event) => setReason(event.target.value)} />
            <div className="pmx-actions">
              <Button kind="danger" size="sm" disabled={busy || !reason.trim()}
                      data-testid="run-cancel-confirm"
                      onClick={() => act("cancel", { reason: reason.trim() })}>
                {busy ? "提交中…" : "确认取消"}
              </Button>
              <Button kind="ghost" size="sm" disabled={busy}
                      onClick={() => { setCancelFor(""); setReason(""); }}>
                放弃
              </Button>
            </div>
          </div>
        )}

        {can_retry && (
          <div className="pmx-inline">
            <Button kind="primary" size="sm" disabled={busy}
                    data-testid="run-retry"
                    onClick={() => act("retry")}>
              {busy ? "提交中…" : "按原参数重跑"}
            </Button>
            <span className="pmx-muted">
              会新建一次尝试并指回这次运行；数据集与引擎版本沿用原记录，若已失效会被拒绝并说明原因。
            </span>
          </div>
        )}
      </section>

      <section className="pmx-section">
        <h2>诊断（{current}）</h2>
        {!diag && <InlineLoading description="读取诊断…" />}
        {diag && (diag.data?.points || []).length === 0 && (
          <p className="pmx-empty">
            这次运行没有可画的诊断点：{diag.meta?.reason || "原因未记录"}。
            <br />系统不会用假数据凑一张图。
          </p>
        )}
        {diag && (diag.data?.points || []).length > 0 && (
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

      <RunReview projectId={projectId} run={selected} />

      <section className="pmx-section" data-testid="run-log">
        <div className="pmx-section__head">
          <h2>运行日志（{current}）</h2>
          {events?.meta?.current_stage && (
            <span className="pmx-muted">当前阶段：{events.meta.current_stage}</span>
          )}
        </div>
        {!events && <InlineLoading description="读取日志…" />}
        {events && (events.data || []).length === 0 && (
          <p className="pmx-empty">
            {events.meta?.reason || "这次运行还没有日志事件。"}
          </p>
        )}
        {events && (events.data || []).length > 0 && (
          <table className="pmx-table pmx-table--inner">
            <thead>
              <tr><th>时间</th><th>阶段</th><th>级别</th><th>内容</th><th>脱敏</th></tr>
            </thead>
            <tbody>
              {events.data.map((event, index) => (
                <tr key={index} className="pmx-row">
                  <td className="pmx-mono">{event.at?.replace("T", " ").slice(0, 19)}</td>
                  <td>{event.stage}</td>
                  <td>
                    <Tag type={event.level === "warn" ? "red" : event.level === "error" ? "red" : "cool-gray"}
                         size="sm">{event.level}</Tag>
                  </td>
                  <td>{event.message}</td>
                  <td className="pmx-mono">{event.redacted ? `${event.redacted} 处` : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}

// QG5 评审操作台：先有分析计划，才有对照物；提交结果后由两个人放行。
// 这里刻意把每一步分开，不做「一键放行」——四眼不是点一下能代替的。
function RunReview({ projectId, run }) {
  const [review, setReview] = useState(null);
  const [planCount, setPlanCount] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [approver, setApprover] = useState("");
  const [signers, setSigners] = useState([]);
  const [report, setReport] = useState("");
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const count = run?.result?.regimens?.length || 0;

  const load = useCallback(() => {
    if (!run || run.task_type !== "模型模拟") return;
    fetch(`/api/v1/ana/reviews?run_id=${encodeURIComponent(run.task_id)}`,
          { headers: authHeaders() })
      .then(read_json)
      .then((body) => setReview(body.data || null))
      .catch((err) => setNotice({ kind: "error", text: err.message }));
  }, [run]);

  // 签署人从「有放行权限的真实用户」里选，排除本次评审的编制人；
  // 自由文本没法保证签署人身份，那在这里被堵死。
  useEffect(() => {
    if (!run || review?.state !== "待复核") return;
    fetch(`/api/v1/ana/eligible-signers?run_id=${encodeURIComponent(run.task_id)}`,
          { headers: authHeaders() })
      .then(read_json)
      .then((body) => {
        const people = (body.data || []).filter((item) => item.user_id !== review.author);
        setSigners(people);
        setReviewer((prev) => prev || people[0]?.user_id || "");
        setApprover((prev) => prev || people[1]?.user_id || people[0]?.user_id || "");
      })
      .catch((err) => setNotice({ kind: "error", text: err.message }));
  }, [run, review?.state, review?.author]);

  useEffect(() => {
    setReport("");
    setNotice(null);
    setPlanCount(count ? String(count) : "");
    setReviewer("");
    setApprover("");
    load();
  }, [load, count]);

  if (!run || run.task_type !== "模型模拟") return null;

  async function call(path, body) {
    setBusy(true);
    setNotice(null);
    try {
      const parsed = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify(body || {}),
      }).then(read_json);
      return parsed.data;
    } catch (err) {
      setNotice({ kind: "error", text: err.message });
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function openReview() {
    const plan = await call("/api/v1/ana/plans", {
      project_id: projectId, items: { 方案数: Number(planCount) },
    });
    if (!plan) return;
    const opened = await call("/api/v1/ana/reviews", {
      run_id: run.task_id, plan_id: plan.plan_id,
    });
    if (opened) {
      setNotice({ kind: "success", text: `评审已开：${opened.review_id}（${opened.state}）` });
      load();
    }
  }

  async function submitResults() {
    const done = await call(`/api/v1/ana/reviews/${encodeURIComponent(review.review_id)}/submit`,
                            { results: { 方案数: count } });
    if (done) {
      setNotice({ kind: "success", text: `结果已提交（${done.state}），等待复核与批准` });
      load();
    }
  }

  async function release() {
    const done = await call(`/api/v1/ana/reviews/${encodeURIComponent(review.review_id)}/release`,
                            { reviewer, approver });
    if (done) {
      setNotice({ kind: "success", text: `已放行（${done.state}），现在可以起草报告` });
      load();
    }
  }

  async function draftReport() {
    const created = await call("/api/v1/rep/reports/from-run", { run_id: run.task_id });
    if (created) {
      setReport(created.report_id);
      setNotice({ kind: "success", text: `报告草稿已生成：${created.report_id}` });
    }
  }

  return (
    <section className="pmx-section" data-testid="review-panel">
      <div className="pmx-section__head">
        <h2>结果评审（QG5）</h2>
        <span className="pmx-muted">
          当前计划期望方案数：{planCount || "—"}；本次结果方案数：{count}
        </span>
      </div>
      <p className="pmx-muted">
        分析结果须先过 QG5 才能写进报告。顺序固定：分析计划 → 开评审 → 提交结果对照
        → 复核人 + 批准人（两人不能是同一人，也不能是编制人）。
      </p>

      {notice && (
        <InlineNotification kind={notice.kind === "error" ? "error" : "success"} lowContrast
                            title={notice.kind === "error" ? "操作被拒" : "已执行"}
                            subtitle={notice.text} />
      )}

      {!review && (
        <div className="pmx-inline">
          <TextInput id="review-plan-count" labelText="分析计划期望：方案数"
                     value={planCount} onChange={(event) => setPlanCount(event.target.value)}
                     data-testid="review-plan-count" />
          <Button size="sm" disabled={busy} data-testid="review-plan" onClick={openReview}>
            创建计划并开评审
          </Button>
        </div>
      )}

      {review && (
        <>
          <dl className="pmx-kv">
            <dt>评审</dt><dd className="pmx-mono">{review.review_id}</dd>
            <dt>状态</dt>
            <dd><Tag size="sm" type={review.state === "已放行" ? "green" : "cool-gray"}>
              {review.state}
            </Tag></dd>
            <dt>计划期望</dt>
            <dd className="pmx-mono">{JSON.stringify(review.plan_items)}</dd>
          </dl>

          {review.state === "编制中" && (
            <div className="pmx-actions">
              <Button size="sm" disabled={busy} data-testid="review-submit"
                      onClick={submitResults}>
                提交结果（方案数 {count}）
              </Button>
            </div>
          )}

          {review.state === "待复核" && (
            <div className="pmx-inline">
              <Select id="review-reviewer" labelText="复核人" value={reviewer}
                      onChange={(event) => setReviewer(event.target.value)}
                      data-testid="review-reviewer">
                {signers.map((item) => (
                  <SelectItem key={item.user_id} value={item.user_id}
                              text={`${item.display_name}（${item.user_id}）`} />
                ))}
              </Select>
              <Select id="review-approver" labelText="批准人" value={approver}
                      onChange={(event) => setApprover(event.target.value)}
                      data-testid="review-approver">
                {signers.map((item) => (
                  <SelectItem key={item.user_id} value={item.user_id}
                              text={`${item.display_name}（${item.user_id}）`} />
                ))}
              </Select>
              <Button size="sm" disabled={busy || !reviewer || !approver}
                      data-testid="review-release" onClick={release}>
                四眼签署放行
              </Button>
            </div>
          )}

          {review.state === "已放行" && (
            <div className="pmx-actions">
              <Button size="sm" disabled={busy} data-testid="review-report"
                      onClick={draftReport}>
                起草报告草稿
              </Button>
              {report && <span className="pmx-muted">报告：{report}</span>}
            </div>
          )}
        </>
      )}
    </section>
  );
}
