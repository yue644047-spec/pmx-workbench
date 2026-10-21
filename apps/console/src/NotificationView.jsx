import React, { useEffect, useState } from "react";
import { Button, InlineLoading, InlineNotification, Tag } from "@carbon/react";
import { authHeaders } from "./api.js";

// 通知中心（P1-FE-12）。
// 排队超时以前只写进库里，没人知道；外部投递失败也没人重投。
// 这一屏把两类记录合成一条时间线，并如实标出「通道有没有配」——
// 没配通道时不显示「已送达」，重投失败也照原样说出来。
export default function NotificationView({ projectId }) {
  const [items, setItems] = useState(null);
  const [meta, setMeta] = useState({});
  const [auditAlerts, setAuditAlerts] = useState([]);
  const [onlyFailed, setOnlyFailed] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!projectId) { setItems(null); return; }
    fetch(`/api/v1/run/notifications?project_id=${encodeURIComponent(projectId)}`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
        return body;
      })
      .then((body) => { setItems(body.data || []); setMeta(body.meta || {}); setError(null); })
      .catch((err) => setError(err.message));
  }, [projectId, version]);

  // 审计链告警是平台级、不属于某个项目；没有审计读权限时安静忽略（403 不报错）
  useEffect(() => {
    if (!projectId) return;
    fetch("/api/v1/gov/audit/checks?limit=50", { headers: authHeaders() })
      .then((res) => (res.ok ? res.json() : null))
      .then((body) => setAuditAlerts((body?.data || []).filter((item) => !item.ok)))
      .catch(() => setAuditAlerts([]));
  }, [projectId, version]);

  const retry = async (recordId) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`/api/v1/run/notifications/${recordId}/retry`, {
        method: "POST", headers: authHeaders({ "Content-Type": "application/json" }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setNotice(body.data.delivered
        ? `已重投给 ${recordId}`
        : `重投未成功：${body.data.error || "未知原因"}（已记一次尝试）`);
      setVersion((value) => value + 1);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (!projectId) {
    return (
      <section className="pmx-section">
        <h2>通知</h2>
        <p className="pmx-empty">先选一个项目：通知与投递记录都按项目归集。</p>
      </section>
    );
  }

  if (!items) {
    return <div className="pmx-loading"><InlineLoading description="读取通知…" /></div>;
  }

  const visible = onlyFailed
    ? items.filter((item) => item.source === "delivery" && item.status === "投递失败")
    : items;

  return (
    <section className="pmx-section" data-testid="notification-center">
      <h2>通知</h2>
      <p className="pmx-muted">
        两类记录合并在这里：站内通知（排队超时）与外部投递记录（含失败原因）。
        「待我处理」在左栏单独显示，这里不重复收集待办。
      </p>

      {error && <InlineNotification kind="error" lowContrast title="操作被拒"
                                    subtitle={`${error}（该区块单独降级）`} />}
      {notice && <InlineNotification kind="success" lowContrast title="重投结果"
                                     subtitle={notice} />}
      {!meta.channel_configured && (
        <InlineNotification kind="warning" lowContrast title="外部通知通道未配置"
                            subtitle="重投会按真实结果记录一次失败尝试；配置通道后同一入口即可真正投递。" />
      )}

      <dl className="pmx-stats" data-testid="notification-summary">
        <div><dt>记录总数</dt><dd className="pmx-mono">{meta.total ?? items.length}</dd></div>
        <div><dt>排队超时</dt><dd className="pmx-mono">{meta.queue_timeout ?? 0}</dd></div>
        <div><dt>投递失败</dt><dd className="pmx-mono">{meta.delivery_failures ?? 0}</dd></div>
        <div><dt>平台审计告警</dt><dd className="pmx-mono">{auditAlerts.length}</dd></div>
      </dl>

      {auditAlerts.length > 0 && (
        <div className="pmx-audit-alerts" data-testid="notification-audit-alerts">
          <h3>平台审计告警</h3>
          <p className="pmx-warn">
            例行校验发现审计链断裂。这里只读展示，处置请到「审计记录」屏复核。
          </p>
          <div className="pmx-table-wrap">
            <table className="pmx-table">
              <thead>
                <tr><th>校验时间</th><th>执行人</th><th>断链位置</th><th>检查条数</th></tr>
              </thead>
              <tbody>
                {auditAlerts.map((item) => (
                  <tr key={item.seq} className="pmx-row">
                    <td className="pmx-mono">
                      {item.checked_at?.replace("T", " ").slice(0, 19)}
                    </td>
                    <td className="pmx-mono">{item.actor}</td>
                    <td><Tag type="red" size="sm">{`seq ${item.broken_seq}`}</Tag></td>
                    <td className="pmx-mono">{item.checked_events ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="pmx-actions">
        <Button size="sm" kind={onlyFailed ? "primary" : "tertiary"}
                onClick={() => setOnlyFailed((value) => !value)}
                data-testid="notification-filter">
          {onlyFailed ? "显示全部" : "只看投递失败"}
        </Button>
      </div>

      {visible.length === 0 ? (
        <p className="pmx-empty">
          {onlyFailed
            ? "没有投递失败的记录。"
            : "还没有通知。排队超过阈值、或外部投递失败时，这里会出现记录。"}
        </p>
      ) : (
        <div className="pmx-table-wrap">
          <table className="pmx-table" data-testid="notification-table">
            <thead>
              <tr><th>时间</th><th>类型</th><th>任务</th><th>接收人</th>
                <th>内容</th><th>状态</th><th>原因</th><th>操作</th></tr>
            </thead>
            <tbody>
              {visible.map((item, index) => (
                <tr key={`${item.source}-${item.record_id || item.task_id}-${index}`}
                    className="pmx-row">
                  <td className="pmx-mono">{item.created_at?.replace("T", " ").slice(0, 19)}</td>
                  <td>
                    <Tag type={item.source === "queue_timeout" ? "blue" : "cool-gray"} size="sm">
                      {item.source === "queue_timeout" ? "排队超时" : "投递"}
                    </Tag>
                  </td>
                  <td className="pmx-mono">{item.task_id || "—"}</td>
                  <td className="pmx-mono">{item.recipient || "—"}</td>
                  <td>{item.message}</td>
                  <td>
                    <Tag type={item.status === "投递失败" ? "red" : "green"} size="sm">
                      {item.status}
                    </Tag>
                  </td>
                  <td className="pmx-muted">{item.error || "—"}</td>
                  <td>
                    {item.source === "delivery" && item.status === "投递失败"
                      ? <button type="button" className="pmx-link" disabled={busy}
                                onClick={() => retry(item.record_id)}>
                          重投
                        </button>
                      : <span className="pmx-muted">—</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
