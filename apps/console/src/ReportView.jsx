import React, { useEffect, useState } from "react";
import { Button, InlineLoading, InlineNotification, Tag, TextInput } from "@carbon/react";
import { authHeaders } from "./api.js";


const STATE_TAG = {
  草稿: "gray",
  待审批: "yellow",
  已批准: "green",
  已归档: "green",
  已作废: "red",
};

// 报告审批屏：列出报告 → 看状态与签名 → 审批/归档
// 重点：签名有效性由**服务端按签署范围重算**，界面只负责显示，不自己判定。
export default function ReportView({ projectId }) {
  const [reports, setReports] = useState(null);
  const [current, setCurrent] = useState("");
  const [signatures, setSignatures] = useState(null);
  const [reviewer, setReviewer] = useState("u-qa");
  const [approver, setApprover] = useState("u-head");
  const [error, setError] = useState(null);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);

  const auth = authHeaders();
  const jsonAuth = { ...auth, "Content-Type": "application/json" };

  const loadReports = async () => {
    if (!projectId) return;
    const res = await fetch(`/api/v1/rep/reports?project_id=${encodeURIComponent(projectId)}`,
                            { headers: auth });
    const body = await res.json();
    if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
    setReports(body.data);
    setCurrent((prev) => prev || (body.data[0]?.report_id ?? ""));
  };

  const loadSignatures = async (reportId) => {
    if (!reportId) return;
    const res = await fetch(`/api/v1/rep/reports/${encodeURIComponent(reportId)}/signatures`,
                            { headers: auth });
    const body = await res.json();
    if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
    setSignatures(body);
  };

  useEffect(() => {
    loadReports().catch((err) => setError(err.message));
  }, [projectId]);

  useEffect(() => {
    loadSignatures(current).catch((err) => setError(err.message));
  }, [current]);

  const act = async (action, payload) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await fetch(`/api/v1/rep/reports/${encodeURIComponent(current)}/${action}`, {
        method: "POST", headers: jsonAuth, body: JSON.stringify(payload),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setMessage(`${action === "approve" ? "已批准" : "已归档"}：${body.data.report_id ?? current}`);
      await loadReports();
      await loadSignatures(current);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (error) {
    return <InlineNotification kind="error" lowContrast title="报告接口失败"
                               subtitle={`${error}（本区块单独降级）`} />;
  }
  if (!reports) {
    return <div className="pmx-loading"><InlineLoading description="读取报告…" /></div>;
  }
  if (reports.length === 0) {
    return (
      <section className="pmx-section">
        <h2>报告审批</h2>
        <p className="pmx-empty">
          还没有报告。报告来自分析结果：先过 QG5 复核，再生成报告，然后提交审批。
        </p>
      </section>
    );
  }

  const report = reports.find((item) => item.report_id === current) || reports[0];
  const seals = signatures?.data || [];
  const meta = signatures?.meta || {};

  return (
    <>
      <section className="pmx-section">
        <h2>报告（{reports.length}）</h2>
        <table className="pmx-table">
          <thead>
            <tr>
              <th>报告</th><th>版本</th><th>状态</th><th>内容哈希</th><th>AI 起草段落</th><th>选择</th>
            </tr>
          </thead>
          <tbody>
            {reports.map((item) => (
              <tr key={item.report_id}
                  className={item.report_id === current ? "pmx-row is-selected" : "pmx-row"}>
                <td className="pmx-mono">{item.report_id}</td>
                <td className="pmx-mono">v{item.version}</td>
                <td><Tag type={STATE_TAG[item.state] || "cool-gray"} size="sm">{item.state}</Tag></td>
                <td className="pmx-mono">{item.content_hash?.slice(0, 16)}…</td>
                <td className="pmx-mono">{item.ai_sections}</td>
                <td>
                  <Button size="sm" kind="ghost" onClick={() => setCurrent(item.report_id)}>
                    {item.report_id === current ? "已选择" : "选择"}
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="pmx-section">
        <h2>电子签名（{seals.length}）</h2>
        <p className="pmx-muted">
          有效性由服务端按**签署范围**重算：报告批准比对报告内容；质量门双签比对门记录内容。
          内容一改，对应签名立即失效（§11.70）。
        </p>
        {seals.length === 0 ? (
          <p className="pmx-empty">这份报告还没有签名。</p>
        ) : (
          <table className="pmx-table">
            <thead>
              <tr><th>签署人</th><th>意图</th><th>范围</th><th>时间戳</th><th>有效性</th></tr>
            </thead>
            <tbody>
              {seals.map((seal) => (
                <tr key={seal.signature_id}>
                  <td>{seal.name || seal.signer}</td>
                  <td>{seal.meaning}</td>
                  <td>{seal.scope === "gate" ? "质量门" : "报告"}</td>
                  <td className="pmx-mono">{seal.signed_at?.replace("T", " ").slice(0, 19)}</td>
                  <td>
                    {seal.valid
                      ? <Tag type="green" size="sm">有效</Tag>
                      : <span><Tag type="red" size="sm">失效</Tag>
                          <span className="pmx-muted"> {seal.invalid_reason}</span></span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {meta.current_hash && (
          <p className="pmx-muted pmx-mono">当前内容哈希：{meta.current_hash.slice(0, 32)}…（状态 {meta.state}）</p>
        )}
      </section>

      <section className="pmx-section">
        <h2>审批与归档：{report.report_id}</h2>
        <div className="pmx-lock__form">
          <TextInput id="rep-reviewer" size="sm" labelText="复核人账号" value={reviewer}
                     onChange={(e) => setReviewer(e.target.value)} />
          <TextInput id="rep-approver" size="sm" labelText="批准人账号" value={approver}
                     onChange={(e) => setApprover(e.target.value)} />
          <Button size="sm" kind="secondary" /* 按状态禁用：状态不对的按钮不该看起来可点（服务端仍会拦，但界面不该骗人） */
          disabled={busy || reviewer === approver || report.state !== "待审批"}
                  onClick={() => act("approve", { reviewer, approver, signer_name: "批准人" })}>
            批准
          </Button>
          <Button size="sm" disabled={busy || report.state !== "已批准"}
                  onClick={() => act("archive", { reviewer, approver })}>
            归档
          </Button>
        </div>
        <p className="pmx-muted">
          批准需要「待审批」状态，归档需要「已批准」状态；当前状态为「{report.state}」，不适用的按钮已禁用。
          即使强行调用，服务端仍会按状态机拒绝并给出原因。
        </p>
        {message && (
          <div className="pmx-status-line">
            <Tag type="green" size="sm">成功</Tag>
            <span className="pmx-mono">{message}</span>
          </div>
        )}
      </section>
    </>
  );
}
