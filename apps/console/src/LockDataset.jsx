import React, { useState } from "react";
import { Button, InlineNotification, Tag, TextInput } from "@carbon/react";
import { authHeaders } from "./api.js";


// 写操作：数据集锁库 + 双签（DAT-01 / QG2）
// 这是控制台里第一个会改数据的动作。签名四要素在提交前就摆明：
// 身份（两个不同账号）、意图（双签放行）、内容哈希（由后端按版本内容计算）、时间戳（后端记录）。
export default function LockDataset({ datasetRef, onLocked }) {
  const [reviewer, setReviewer] = useState("u-dm");
  const [approver, setApprover] = useState("u-owner");
  const [reauthCode, setReauthCode] = useState("");
  const [message, setMessage] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  if (!datasetRef) {
    return <p className="pmx-empty">先选择一个数据集。</p>;
  }
  const [code, version] = datasetRef.split("@");
  const samePerson = reviewer.trim() === approver.trim();

  const submit = async () => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await fetch(
        `/api/v1/dat/datasets/${encodeURIComponent(code)}/lock`,
        {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({
            version: Number(version || 1),
            signatures: { 数据管理员: reviewer.trim(), 项目负责人: approver.trim() },
            reauth_code: reauthCode.trim(),
          }),
        });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setMessage(`已锁库：${body.data.dataset}（${body.data.locked_at?.replace("T", " ").slice(0, 19)}）`);
      if (onLocked) onLocked();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="pmx-lock">
      <h3>锁库并双签：{datasetRef}</h3>
      <p className="pmx-muted">
        编制 → 复核 → 批准必须由不同账号完成。锁库后血缘与数据冻结，不可再改写。
      </p>
      <div className="pmx-lock__form">
        <TextInput id="lock-reviewer" size="sm" labelText="复核人（数据管理员账号）"
                   value={reviewer} onChange={(e) => setReviewer(e.target.value)} />
        <TextInput id="lock-approver" size="sm" labelText="批准人（项目负责人账号）"
                   value={approver} onChange={(e) => setApprover(e.target.value)} />
        <TextInput id="lock-reauth" size="sm" labelText="动态码（启用二次认证后必填）"
                   value={reauthCode} onChange={(e) => setReauthCode(e.target.value)} />
        <Button size="sm" disabled={busy || samePerson || !reviewer || !approver} onClick={submit}>
          {busy ? "提交中…" : "锁库并双签"}
        </Button>
        {samePerson && (
          <span className="pmx-warn">两个账号不能相同（四眼原则）</span>
        )}
      </div>
      {message && (
        <div className="pmx-status-line">
          <Tag type="green" size="sm">成功</Tag>
          <span className="pmx-mono">{message}</span>
        </div>
      )}
      {error && (
        <InlineNotification kind="error" lowContrast title="锁库被拒" subtitle={error} />
      )}
    </div>
  );
}
