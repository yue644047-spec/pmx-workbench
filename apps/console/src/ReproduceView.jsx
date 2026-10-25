import React, { useState } from "react";
import { Button, FileUploaderButton, InlineNotification, Tag, TextArea } from "@carbon/react";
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
  const [auto, setAuto] = useState(null);
  const [pdf, setPdf] = useState(null);      // { name, base64 }：选的是 PDF 就走 PDF 通道

  // 选文件：PDF 走文字层抽取，txt 直接读文本。两者都只把内容发给本机服务。
  const pickFile = (file) => {
    if (!file) return;
    const reader = new FileReader();
    const isPdf = file.name.toLowerCase().endsWith(".pdf");
    reader.onload = () => {
      if (isPdf) {
        const base64 = String(reader.result).split(",")[1] || "";
        setPdf({ name: file.name, base64 });
      } else {
        setPdf(null);
        page_setText(String(reader.result || ""));
      }
    };
    if (isPdf) reader.readAsDataURL(file);
    else reader.readAsText(file, "utf-8");
  };

  function page_setText(value) {
    setText(value);
  }

  // 一键复现：把正文里的浓度表自己认出来，跑引擎、对齐指标、给结论或缺口。
  // 停下来时把 next_actions 原样显示，不替用户猜下一步。
  const runAuto = async () => {
    setBusy(true);
    setError(null);
    setAuto(null);
    setMode("一键复现");
    try {
      const payload = pdf
        ? { content_base64: pdf.base64, filename: pdf.name, project_id: projectId }
        : { text, project_id: projectId };
      const res = await fetch("/api/v1/ai/reproduce/auto", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(payload),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setAuto(body.data);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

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
          <Button size="sm" kind="primary" disabled={busy} onClick={runAuto}>
            一键复现
          </Button>
          <Button size="sm" disabled={busy} onClick={() => run(false)}>规则抽取</Button>
          <Button size="sm" kind="secondary" disabled={busy} onClick={() => run(true)}>
            LLM 增强抽取
          </Button>
          <FileUploaderButton labelText="上传报告（PDF / TXT）" size="sm" accept={[".pdf", ".txt"]}
                              disabled={busy}
                              onChange={(event) => pickFile(event.target.files?.[0])} />
        </div>
        {pdf && (
          <p className="pmx-muted">
            已选：{pdf.name}（将走 PDF 文字层抽取；扫描件没有文字层会明确失败）
          </p>
        )}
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

      {auto && (
        <section className="pmx-section">
          <h2>一键复现：结论与缺口</h2>
          <div className="pmx-stack">
            <div>
              <Tag type={auto.status === "done" ? "green" : (auto.status === "blocked" ? "yellow" : "red")}
                   size="sm">
                {auto.status === "done" ? "已复现" : (auto.status === "blocked" ? "停在半路" : "未复现")}
              </Tag>
              <span className="pmx-mono"> {auto.summary}</span>
            </div>
            <p className="pmx-muted">
              从正文认到 {auto.data?.tables_used ?? 0} 张表、{auto.data?.rows ?? 0} 行数据
              {auto.data?.dose ? `，剂量按 ${auto.data.dose} mg 处理` : "，报告里没写剂量"}。
              {auto.data?.mode === "nlme"
                ? `按群体模型（一室口服）拟合了 ${auto.data.subjects} 名受试者。`
                : "按非房室分析逐人计算。"}
              引擎只会用你自己给的数据，不会去网上抓。
            </p>
            {auto.reproduction?.computed && (
              <dl className="pmx-kv">
                {Object.entries(auto.reproduction.computed).map(([name, value]) => (
                  <React.Fragment key={name}>
                    <dt>{name}</dt>
                    <dd className="pmx-mono">
                      {Number(value).toFixed(4)}
                      {auto.reproduction.deviations?.[name] !== undefined
                        && `（与报告差 ${(100 * auto.reproduction.deviations[name]).toFixed(1)}%）`}
                    </dd>
                  </React.Fragment>
                ))}
              </dl>
            )}
            {auto.next_actions?.length > 0 && (
              <ul className="pmx-list">
                {auto.next_actions.map((action) => <li key={action}>{action}</li>)}
              </ul>
            )}
            {auto.record_markdown && (
              <div className="pmx-actions">
                <Button
                  size="sm"
                  kind="tertiary"
                  onClick={() => {
                    // 记录就是记录：导出原始 Markdown，不改写、不裁掉「还差什么」
                    const blob = new Blob([auto.record_markdown],
                                          { type: "text/markdown;charset=utf-8" });
                    const url = URL.createObjectURL(blob);
                    const link = document.createElement("a");
                    link.href = url;
                    link.download = `论文复现记录-${new Date().toISOString().slice(0, 10)}.md`;
                    link.click();
                    URL.revokeObjectURL(url);
                  }}
                >
                  导出复现记录
                </Button>
              </div>
            )}
          </div>
        </section>
      )}
    </>
  );
}
