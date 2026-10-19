import React, { useEffect, useState } from "react";
import { InlineLoading, InlineNotification, Tag } from "@carbon/react";
import { authHeaders } from "./api.js";


const STATE_TAG = {
  已放行: "green",
  已批准: "green",
  草稿: "gray",
  待复核: "yellow",
  复核通过: "blue",
  退回: "red",
  已作废: "red",
};

// 第四屏：四眼与签署（GOV-04 / §5 电子签名四要素）
// 只读：展示门记录 + 三签角色 + 每条签署的身份/时间戳/内容哈希/意图
export default function QualityView({ projectId }) {
  const [records, setRecords] = useState(null);
  const [error, setError] = useState(null);
  const [expanded, setExpanded] = useState("");

  useEffect(() => {
    if (!projectId) return;
    fetch(`/api/v1/gov/quality/records?project_id=${encodeURIComponent(projectId)}`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
        return body;
      })
      .then((body) => setRecords(body.data))
      .catch((err) => setError(err.message));
  }, [projectId]);

  if (error) {
    return (
      <InlineNotification kind="error" lowContrast title="读取质量门失败"
                          subtitle={`${error}（本区块单独降级）`} />
    );
  }
  if (!records) {
    return <div className="pmx-loading"><InlineLoading description="读取质量门与签署…" /></div>;
  }
  if (records.length === 0) {
    return (
      <section className="pmx-section">
        <h2>四眼与签署</h2>
        <p className="pmx-empty">
          该项目还没有质量门记录。门记录在对相应对象（项目立项、数据集、分析结果）发起申请后产生。
        </p>
      </section>
    );
  }

  return (
    <section className="pmx-section">
      <h2>四眼与签署（{records.length} 条门记录）</h2>
      <p className="pmx-muted">
        编制 → 复核 → 批准 必须由不同账号完成；每条签署的身份、时间戳、内容哈希、意图缺一不可。
        点击一行展开签署明细。
      </p>
      <table className="pmx-table">
        <thead>
          <tr>
            <th>门</th>
            <th>对象</th>
            <th>状态</th>
            <th>编制 / 复核 / 批准</th>
            <th>签署数</th>
            <th>更新时间</th>
          </tr>
        </thead>
        <tbody>
          {records.map((record, index) => {
            const key = `${record.gate}-${index}`;
            const isOpen = expanded === key;
            const seals = record.signatures || [];
            const threeDistinct = new Set(
              [record.author, record.reviewer, record.approver].filter(Boolean)).size;
            return (
              <React.Fragment key={key}>
                <tr onClick={() => setExpanded(isOpen ? "" : key)} className="pmx-row">
                  <td className="pmx-mono">{record.gate}</td>
                  <td className="pmx-mono">{record.object}</td>
                  <td><Tag type={STATE_TAG[record.state] || "cool-gray"} size="sm">{record.state}</Tag></td>
                  <td>
                    {record.author || "—"} / {record.reviewer || "—"} / {record.approver || "—"}
                    {threeDistinct > 0 && threeDistinct < 3 && (
                      <span className="pmx-warn">（尚有角色未签）</span>
                    )}
                  </td>
                  <td className="pmx-mono">{seals.length}</td>
                  <td className="pmx-mono">{record.updated_at?.replace("T", " ").slice(0, 19) || "—"}</td>
                </tr>
                {isOpen && (
                  <tr>
                    <td colSpan={6} className="pmx-detail">
                      {seals.length === 0 ? (
                        <p className="pmx-empty">没有电子签名记录。</p>
                      ) : (
                        <table className="pmx-table pmx-table--inner">
                          <thead>
                            <tr>
                              <th>签署人</th><th>意图</th><th>时间戳</th>
                              <th>内容哈希（前 16 位）</th><th>状态</th>
                            </tr>
                          </thead>
                          <tbody>
                            {seals.map((seal, i) => (
                              <tr key={`${seal.signer}-${i}`}>
                                <td>{seal.name || seal.signer}</td>
                                <td>{seal.meaning}</td>
                                <td className="pmx-mono">{seal.signed_at?.replace("T", " ").slice(0, 19)}</td>
                                <td className="pmx-mono">{seal.content_hash?.slice(0, 16)}…</td>
                                <td title={seal.invalid_reason || ""}>
                                  {/* 只看 revoked 会把「签的是旧版本」显示成「有效」；
                                      有效性以服务端按 entity_hash 重算的 valid 为准（P0-4） */}
                                  {seal.valid
                                    ? <Tag type="green" size="sm">有效</Tag>
                                    : <Tag type="red" size="sm">{seal.validity || "未校验"}</Tag>}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      )}
                      {record.entity_hash && (
                        <p className="pmx-muted pmx-mono">
                          门记录内容哈希：{record.entity_hash.slice(0, 32)}…
                        </p>
                      )}
                    </td>
                  </tr>
                )}
              </React.Fragment>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}
