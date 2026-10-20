import React, { useEffect, useState } from "react";
import { InlineLoading, InlineNotification, Tag } from "@carbon/react";
import { authHeaders } from "./api.js";

// 质量门总览（P1-FE-10）。
// 链路条只回答「到没到」；卡住的人真正想知道的是「缺哪一条证据、谁退回来的」。
// 八道门全列出来，包括一次都没碰过的——看不见的门会被忘掉。
const STATE_TAG = {
  已放行: "green",
  待复核: "yellow",
  待批准: "blue",
  已驳回: "red",
  已作废: "red",
  编制中: "gray",
  未开始: "gray",
};

function evidencePairs(evidence) {
  return Object.entries(evidence || {});
}

export default function GatesView({ projectId }) {
  const [gates, setGates] = useState(null);
  const [meta, setMeta] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!projectId) return;
    fetch(`/api/v1/gov/quality/overview?project_id=${encodeURIComponent(projectId)}`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
        return body;
      })
      .then((body) => { setGates(body.data || []); setMeta(body.meta || null); })
      .catch((err) => setError(err.message));
  }, [projectId]);

  if (!projectId) {
    return (
      <section className="pmx-section">
        <h2>质量门</h2>
        <p className="pmx-empty">先选一个项目：质量门记录是挂在项目对象上的。</p>
      </section>
    );
  }

  if (error) {
    return (
      <InlineNotification kind="error" lowContrast title="读取质量门失败"
                          subtitle={`${error}（该区块单独降级）`} />
    );
  }
  if (!gates) {
    return <div className="pmx-loading"><InlineLoading description="读取质量门…" /></div>;
  }

  return (
    <section className="pmx-section">
      <h2>质量门</h2>
      <p className="pmx-muted">
        八道门各自需要哪些证据、现在缺什么、最近一次动作是谁做的。
        放行必须由不同的人复核与批准；缺项没补齐时提交会被拒，这里会显示缺哪一条。
      </p>
      <p className="pmx-status-line" data-testid="gate-summary">
        <Tag type={meta.released === meta.total ? "green" : "gray"} size="sm">
          {`已放行 ${meta.released} / ${meta.total}`}
        </Tag>
        <span className="pmx-muted">未放行的门不代表失败，只代表还没轮到或证据没齐。</span>
      </p>

      <div className="pmx-table-wrap">
        <table className="pmx-table" data-testid="gate-overview">
          <thead>
            <tr>
              <th>门</th>
              <th>名称</th>
              <th>状态</th>
              <th>判据与缺项</th>
              <th>已有证据</th>
              <th>最近动作</th>
            </tr>
          </thead>
          <tbody>
            {gates.map((gate) => (
              <tr key={gate.gate} className="pmx-row">
                <td className="pmx-mono">{gate.gate}</td>
                <td>{gate.name}</td>
                <td>
                  <Tag type={STATE_TAG[gate.state] || "cool-gray"} size="sm">{gate.state}</Tag>
                  {gate.released > 1 && (
                    <span className="pmx-muted">{`（已放行 ${gate.released} 项）`}</span>
                  )}
                </td>
                <td>
                  {gate.criteria.map((item) => {
                    const missing = gate.missing.includes(item);
                    const got = item in gate.evidence && gate.evidence[item];
                    return (
                      <div key={item} className={missing ? "pmx-warn" : "pmx-muted"}>
                        {missing ? "✗ " : (got ? "✓ " : "· ")}{item}
                      </div>
                    );
                  })}
                </td>
                <td>
                  {evidencePairs(gate.evidence).length === 0
                    ? <span className="pmx-muted">—</span>
                    : evidencePairs(gate.evidence).map(([key, value]) => (
                      <div key={key} className="pmx-mono">
                        {key}：{String(value)}
                      </div>
                    ))}
                </td>
                <td>
                  {gate.history.length === 0
                    ? <span className="pmx-muted">—</span>
                    : gate.history.slice(-2).map((item, index) => (
                      <div key={index} className="pmx-muted">
                        {item.text}（{item.actor || "—"}）
                      </div>
                    ))}
                  {gate.updated_at && (
                    <div className="pmx-mono pmx-muted">
                      {gate.updated_at.replace("T", " ").slice(0, 19)}
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
