import React, { useCallback, useEffect, useState } from "react";
import { Button, InlineLoading, InlineNotification, Select, SelectItem, Tag, TextArea,
         TextInput } from "@carbon/react";
import { authHeaders } from "./api.js";
import { getUserId } from "./auth.js";


// 写操作：数据集锁库（DAT-03 / QG2）。
// 关键变化：**签名人就是当前登录身份**，界面不再让人填别人的账号。
// 两个人各自登录各签一次，缺谁由服务端给，界面照单显示。
export default function LockDataset({ datasetRef, onLocked }) {
  const [status, setStatus] = useState(null);
  const [role, setRole] = useState("");
  const [comment, setComment] = useState("");
  const [reauthCode, setReauthCode] = useState("");
  const [message, setMessage] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const user = getUserId() || "";

  const code = (datasetRef || "").split("@")[0];
  const version = Number((datasetRef || "").split("@")[1] || 1);

  const load = useCallback(() => {
    if (!code) return;
    fetch(`/api/v1/dat/datasets/${encodeURIComponent(code)}/lock/signatures`
          + `?version=${version}`, { headers: authHeaders() })
      .then(async (response) => {
        const body = await response.json();
        if (!response.ok) throw new Error(body.detail || response.statusText);
        return body.data;
      })
      .then((data) => {
        setStatus(data);
        setRole((prev) => (prev && data.missing.includes(prev) ? prev : data.missing[0] || ""));
      })
      .catch((err) => setError(err.message));
  }, [code, version]);

  useEffect(() => { load(); }, [load]);

  if (!datasetRef) {
    return <p className="pmx-empty">先选择一个数据集。</p>;
  }

  const submit = async () => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const response = await fetch(
        `/api/v1/dat/datasets/${encodeURIComponent(code)}/lock/sign`,
        {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ version, role, comment: comment.trim(),
                                 reauth_code: reauthCode.trim() }),
        });
      const body = await response.json();
      if (!response.ok) {
        throw new Error(`${body.code || response.status}：${body.detail || response.statusText}`);
      }
      setStatus(body.data);
      setReauthCode("");
      if (body.data.locked) {
        setMessage(`已锁库：${body.data.dataset}（${body.data.locked_at?.replace("T", " ").slice(0, 19)}）`);
        if (onLocked) onLocked();
      } else {
        setMessage(`已签署「${role}」。还差：${(body.data.missing || []).join("、")}`
                   + "（需该角色的人自己登录后签）");
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="pmx-lock">
      <h3>锁库双签：{datasetRef}</h3>
      <p className="pmx-muted">
        签名人固定为**你当前登录的身份**（{user || "未识别"}），不能替别人签。
        数据管理员与项目负责人各自登录签一次；两人签完自动锁库，血缘与数据随之冻结。
      </p>

      {!status && <InlineLoading description="读取签署进度…" />}

      {status && status.locked && (
        <div className="pmx-status-line">
          <Tag type="green" size="sm">已锁库</Tag>
          <span className="pmx-mono">
            {status.dataset} · {status.locked_at?.replace("T", " ").slice(0, 19)}
          </span>
        </div>
      )}

      {status && !status.locked && (
        <>
          <div className="pmx-lock__progress">
            <span className="pmx-muted">签署进度：</span>
            {status.required.map((item) => {
              const signed = status.signed.find((entry) => entry.role === item);
              return (
                <Tag key={item} type={signed ? "green" : "cool-gray"} size="sm">
                  {item}：{signed ? signed.signer : "待签"}
                </Tag>
              );
            })}
          </div>
          <p className="pmx-muted">
            还差：{status.missing.length ? status.missing.join("、") : "无"}
            　（如果这一位不是你，请让他用自己的账号登录后签署）
          </p>

          <div className="pmx-lock__form">
            <Select id="lock-role" size="sm" labelText="你要签的角色" value={role}
                    onChange={(event) => setRole(event.target.value)}>
              {status.missing.map((item) => (
                <SelectItem key={item} value={item} text={item} />
              ))}
            </Select>
            <TextInput id="lock-reauth" size="sm"
                       labelText="动态码（启用二次认证后必填）"
                       value={reauthCode}
                       onChange={(event) => setReauthCode(event.target.value)} />
            <TextArea id="lock-comment" labelText="签署意见（可选）" rows={2}
                      value={comment} onChange={(event) => setComment(event.target.value)} />
            <Button size="sm" disabled={busy || !role || !user} onClick={submit}
                    data-testid="lock-sign">
              {busy ? "提交中…" : `以「${user || "当前身份"}」签署`}
            </Button>
          </div>
        </>
      )}

      {status && status.signed.length > 0 && (
        <table className="pmx-table pmx-table--inner">
          <thead><tr><th>角色</th><th>签名人</th><th>意见</th><th>二次认证</th><th>时间</th></tr></thead>
          <tbody>
            {status.signed.map((item) => (
              <tr key={item.role} className="pmx-row">
                <td>{item.role}</td>
                <td className="pmx-mono">{item.signer}</td>
                <td>{item.comment || "—"}</td>
                <td>{item.reauthenticated ? "已做" : "未启用"}</td>
                <td className="pmx-mono">{item.at?.replace("T", " ").slice(0, 19)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {message && (
        <div className="pmx-status-line">
          <Tag type="green" size="sm">已执行</Tag>
          <span className="pmx-mono">{message}</span>
        </div>
      )}
      {error && (
        <InlineNotification kind="error" lowContrast title="签署被拒" subtitle={error} />
      )}
    </div>
  );
}
