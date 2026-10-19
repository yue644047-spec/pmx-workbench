import React, { useState } from "react";
import { Button, InlineNotification, Tag, TextArea } from "@carbon/react";
import { authHeaders } from "./api.js";


// 论文复现智能体：粘贴论文文本 → 规则抽取 / LLM 增强抽取 → 看字段、缺失、冲突
// 界面只展示服务端结果；缺失与冲突一律显示，不隐藏。
export default function ReproduceView({ projectId }) {
  const [text, setText] = useState(
    "Population PK of a Model Drug (doi:10.1234/demo.2024.001)\n" +
    "Methods: NLME with FOCE. Data: GSE123456.\n" +
    "Results: CL = 1.50 L/h, AUC_inf = 66.667 mg/L*h.\n");
  const [result, setResult] = useState(null);
  const [mode, setMode] = useState("");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const run = async (useLlm) => {
    setBusy(true);
    setError(null);
    setResult(null);
    setMode(useLlm ? "LLM 增强抽取" : "规则抽取");
    try {
      const url = useLlm ? "/api/v1/ai/reproduce/extract-llm" : "/api/v1/ai/reproduce/extract";
      const res = await fetch(url, {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ text, project_id: projectId }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setResult(body.data);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <section className="pmx-section">
        <h2>论文复现：信息抽取</h2>
        <p className="pmx-muted">
          规则抽取不联网、不花钱；LLM 增强抽取需要配置模型客户端，未配置会明确失败（不会静默退回规则）。
          抽不到的字段进「缺失」，规则与模型的冲突进「冲突」——两者都显示出来，不隐藏。
        </p>
        <TextArea id="paper-text" labelText="论文文本（摘要或方法部分）" rows={6} value={text}
                  onChange={(event) => setText(event.target.value)} />
        <div className="pmx-actions">
          <Button size="sm" disabled={busy} onClick={() => run(false)}>规则抽取</Button>
          <Button size="sm" kind="secondary" disabled={busy} onClick={() => run(true)}>
            LLM 增强抽取
          </Button>
        </div>
      </section>

      {error && (
        <InlineNotification kind="error" lowContrast title={`${mode}失败`}
                            subtitle={`${error}（该区块单独降级，规则抽取仍可用）`} />
      )}

      {result && (
        <div className="pmx-columns pmx-columns--dataset">
          <section className="pmx-section">
            <h2>抽取结果（{mode}）</h2>
            <dl className="pmx-kv">
              <dt>标题</dt><dd>{result.title || "—"}</dd>
              <dt>DOI</dt><dd className="pmx-mono">{result.doi || "—"}</dd>
              <dt>数据源</dt>
              <dd className="pmx-mono">
                {[...(result.accessions || []), ...(result.dataset_urls || [])].join("、") || "—"}
              </dd>
              <dt>算法</dt>
              <dd>{result.algorithms?.length ? result.algorithms.join("、") : "—"}</dd>
              <dt>报告指标</dt>
              <dd className="pmx-mono">
                {Object.keys(result.reported || {}).length
                  ? Object.entries(result.reported).map(([k, v]) => `${k}=${v}`).join("、")
                  : "—"}
              </dd>
            </dl>
          </section>

          <section className="pmx-section">
            <h2>缺失与冲突</h2>
            <p className="pmx-muted">缺失 = 抽取不到、也不会去猜的字段；冲突 = 规则与模型给出不同值时保留规则并记录差异。</p>
            <div className="pmx-stack">
              {result.missing?.length ? (
                result.missing.map((item) => (
                  <div key={item}><Tag type="yellow" size="sm">缺失</Tag> <span className="pmx-mono">{item}</span></div>
                ))
              ) : (
                <div><Tag type="green" size="sm">无缺失</Tag></div>
              )}
              {result.conflicts?.map((item) => (
                <div key={item}><Tag type="red" size="sm">冲突</Tag> <span className="pmx-mono">{item}</span></div>
              ))}
              {Object.entries(result.sources || {}).map(([field, source]) => (
                <div key={field}>
                  <Tag type="cool-gray" size="sm">{source}</Tag>
                  <span className="pmx-mono"> {field}</span>
                </div>
              ))}
            </div>
          </section>
        </div>
      )}
    </>
  );
}
