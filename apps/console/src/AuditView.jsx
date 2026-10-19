import React, { useCallback, useEffect, useState } from "react";
import {
  Button,
  InlineLoading,
  InlineNotification,
  Tag,
  TextInput,
} from "@carbon/react";
import { authHeaders } from "./api.js";

// 审计检索（P1-FE-01）：能按对象 / 操作人 / 动作 / 时间筛，
// 并且**必须把哈希链校验结果摆在最上面**——给一份列表而不说它是否完整，
// 等于让人对着一堆可能被改过的记录做判断。
const EMPTY_FILTERS = {
  object_type: "",
  object_id: "",
  actor_id: "",
  action: "",
  since: "",
  until: "",
};

function queryString(filters) {
  const params = new URLSearchParams();
  Object.entries(filters).forEach(([key, value]) => {
    if (value) params.set(key, value);
  });
  const text = params.toString();
  return text ? `?${text}` : "";
}

function shortTime(value) {
  if (!value) return "—";
  return value.replace("T", " ").slice(0, 19);
}

const OUTCOME_TAG = {
  allow: "green",
  deny: "red",
};

export default function AuditView() {
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const [applied, setApplied] = useState(EMPTY_FILTERS);
  const [rows, setRows] = useState(null);
  const [meta, setMeta] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (current) => {
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(`/api/v1/gov/audit${queryString(current)}`,
                                   { headers: authHeaders() });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(`${body.code || response.status}：${body.detail || response.statusText}`);
      }
      setRows(body.data || []);
      setMeta(body.meta || null);
    } catch (err) {
      setError(err.message);
      setRows([]);
      setMeta(null);
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => { load(applied); }, [applied, load]);

  const apply = () => setApplied({ ...filters });

  const update = (key) => (event) => setFilters((prev) => ({ ...prev, [key]: event.target.value }));

  const exportCsv = async () => {
    setError(null);
    try {
      const response = await fetch(`/api/v1/gov/audit/export${queryString(applied)}`,
                                   { headers: authHeaders() });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(`${body.code || response.status}：${body.detail || response.statusText}`);
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "audit-trail.csv";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(`导出失败：${err.message}`);
    }
  };

  return (
    <section className="pmx-section">
      <h2>审计记录</h2>
      <p className="pmx-muted">
        合规第一问是「谁在什么时候改了哪个对象」。这里按对象、操作人、动作与时间筛选，
        每条记录都串在哈希链上；链断了会直接标出来，而不是给一份看起来正常的列表。
      </p>

      <div className="pmx-form pmx-audit__filters">
        <TextInput id="audit-object-type" size="sm" labelText="对象类型（如 project / signature）"
                   value={filters.object_type} onChange={update("object_type")} />
        <TextInput id="audit-object-id" size="sm" labelText="对象编号"
                   value={filters.object_id} onChange={update("object_id")} />
        <TextInput id="audit-actor" size="sm" labelText="操作人"
                   value={filters.actor_id} onChange={update("actor_id")} />
        <TextInput id="audit-action" size="sm" labelText="动作（create / sign / export…）"
                   value={filters.action} onChange={update("action")} />
        <label className="pmx-muted" htmlFor="audit-since">
          起始日期
          <input id="audit-since" type="date" value={filters.since} onChange={update("since")} />
        </label>
        <label className="pmx-muted" htmlFor="audit-until">
          结束日期
          <input id="audit-until" type="date" value={filters.until} onChange={update("until")} />
        </label>
      </div>

      <div className="pmx-actions">
        <Button size="sm" disabled={busy} onClick={apply} data-testid="audit-query">查询</Button>
        <Button size="sm" kind="tertiary" disabled={busy} onClick={exportCsv}
                data-testid="audit-export">导出 CSV</Button>
      </div>

      {error && (
        <InlineNotification kind="error" lowContrast title="审计检索失败"
                            subtitle={`${error}（该区块单独降级，其余页面不受影响）`} />
      )}

      {meta && (
        <p className="pmx-status-line pmx-audit__status" data-testid="audit-chain-status">
          {meta.chain_ok ? (
            <Tag type="green" size="sm">哈希链完整</Tag>
          ) : (
            <Tag type="red" size="sm">{`哈希链在 seq ${meta.broken_seq} 断开`}</Tag>
          )}
          <span className="pmx-muted">{`共 ${meta.count} 条（最多显示 500 条）`}</span>
        </p>
      )}

      {!rows && <div className="pmx-loading"><InlineLoading description="读取审计记录…" /></div>}

      {rows && rows.length === 0 && !error && (
        <p className="pmx-empty">
          这个筛选条件下没有记录。放宽条件，或确认对象编号是否带版本（如 DS-01@1）。
        </p>
      )}

      {rows && rows.length > 0 && (
        <div className="pmx-table-wrap">
          <table className="pmx-table" data-testid="audit-table">
            <thead>
              <tr>
                <th>序号</th>
                <th>时间</th>
                <th>操作人</th>
                <th>动作</th>
                <th>对象</th>
                <th>结果</th>
                <th>原因</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.seq} className="pmx-row">
                  <td className="pmx-mono">{row.seq}</td>
                  <td className="pmx-mono">{shortTime(row.occurred_at)}</td>
                  <td className="pmx-mono">{row.actor_id}</td>
                  <td>{row.action}</td>
                  <td className="pmx-mono">{row.object_type}{row.object_id ? `:${row.object_id}` : ""}</td>
                  <td>
                    <Tag type={OUTCOME_TAG[row.outcome] || "cool-gray"} size="sm">
                      {row.outcome === "deny" ? "拒绝" : "允许"}
                    </Tag>
                  </td>
                  <td>{row.reason || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
