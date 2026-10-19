import React, { useEffect, useState } from "react";
import { Button, InlineNotification, Tag, TextArea, TextInput } from "@carbon/react";
import { friendlyError, friendlyDetail } from "./messages.js";

const DEV_USER = "admin";

// 「开始」：人只做三件事 —— 上传、回答、决策。
// 页面永远只推进一步：先给系统看文档 → 它说自己理解到什么 → 一次问一个问题 → 最后给执行计划。
export default function IntakeView({ projectId, onGoTo }) {
  const [filename, setFilename] = useState("我的文档.txt");
  const [text, setText] = useState("");
  const [session, setSession] = useState(null);
  const [value, setValue] = useState("");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [datasetCode, setDatasetCode] = useState("DS-INTAKE");
  const [csv, setCsv] = useState("USUBJID,TIME,CONC\nS1,0,0\nS1,0.5,9.28\nS1,1,8.61\n"
                                + "S1,2,7.41\nS1,4,5.49\nS1,6,4.07\nS1,8,3.01\nS1,12,1.65\n");
  const [outcome, setOutcome] = useState(null);
  const [steps, setSteps] = useState([]);

  const post = async (url, payload) => {
    const res = await fetch(url, {
      method: "POST",
      headers: { "X-User-Id": DEV_USER, "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await res.json();
    if (!res.ok) throw new Error(`${body.code || res.status}：${friendlyDetail(body.detail) || res.statusText}`);
    return body.data;
  };

  const submitDoc = async () => {
    setBusy(true); setError(null);
    try {
      setSession(await post("/api/v1/intake",
                            pdfBase64 ? { filename, content_base64: pdfBase64 }
                                      : { filename, text }));
    } catch (err) { setError(friendlyError(err.message)); } finally { setBusy(false); }
  };

  const submitAnswer = async () => {
    if (!session?.next_question) return;
    setBusy(true); setError(null);
    try {
      setSession(await post(`/api/v1/intake/${session.session_id}/answer`,
                            { key: session.next_question.key, value }));
      setValue("");
    } catch (err) { setError(friendlyError(err.message)); } finally { setBusy(false); }
  };

  const runPlan = async () => {
    setBusy(true); setError(null); setOutcome(null);
    try {
      const rows = csv.trim().split(/\r?\n/).filter(Boolean).map((line, index, all) => {
        const cells = line.split(",");
        if (index === 0) { all.header = cells; return null; }
        return Object.fromEntries(cells.map((cell, i) => [all.header[i], cell]));
      }).filter(Boolean);
      setOutcome(await post(`/api/v1/intake/${session.session_id}/execute`,
                            { project_id: projectId || "prj-unknown",
                              dataset_code: datasetCode, rows }));
    } catch (err) { setError(friendlyError(err.message)); } finally { setBusy(false); }
  };

  const [pdfBase64, setPdfBase64] = useState("");

  const pickFile = async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    setFilename(file.name);
    if (file.name.toLowerCase().endsWith(".pdf")) {
      // PDF 交给后端抽文字层（扫描件会被明确拒绝，不会静默变成空文档）
      const buffer = await file.arrayBuffer();
      const bytes = new Uint8Array(buffer);
      let binary = "";
      bytes.forEach((b) => { binary += String.fromCharCode(b); });
      setPdfBase64(btoa(binary));
      setText("");
    } else {
      setPdfBase64("");
      setText(await file.text());
    }
  };

  useEffect(() => {
    if (!projectId) return;
    fetch(`/api/v1/console/next-steps?project_id=${encodeURIComponent(projectId)}`,
          { headers: { "X-User-Id": DEV_USER } })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        return body;
      })
      .then((body) => setSteps(body.data || []))
      .catch(() => setSteps([]));
  }, [projectId]);

  return (
    <>
      {steps.length > 0 && (
        <section className="pmx-section pmx-next">
          <h2>现在该做什么</h2>
          <ol className="pmx-next__list">
            {steps.map((step, index) => (
              <li key={`${step.target}-${index}`}>
                <button type="button" className="pmx-next__action"
                        onClick={() => onGoTo && onGoTo(step.target)}>
                  {step.action}
                </button>
                <span className="pmx-muted">{step.why}</span>
              </li>
            ))}
          </ol>
        </section>
      )}

      <section className="pmx-section">
        <h2>开始：把文档交给系统</h2>
        <p className="pmx-muted">
          你只管上传或粘贴文档。系统先告诉你它看懂了什么，然后一次只问一个必须问的问题；
          信息够了就给出自动执行计划。
        </p>
        <div className="pmx-file-row">
          <label className="cds--btn cds--btn--sm cds--btn--tertiary" htmlFor="intake-file">
            选择文档文件
          </label>
          <input id="intake-file" type="file" accept=".txt,.md,.csv,.pdf,application/pdf,text/plain"
                 onChange={pickFile} style={{ display: "none" }} />
          <span className="pmx-muted">支持文本文件与 PDF（PDF 只读文字层；扫描件需先 OCR）</span>
        </div>
        <TextInput id="intake-name" size="sm" labelText="文档名称" value={filename}
                   onChange={(e) => setFilename(e.target.value)} />
        <TextArea id="intake-text" labelText="文档内容" rows={6} value={text}
                  onChange={(e) => setText(e.target.value)} />
        <div className="pmx-actions">
          <Button size="sm" disabled={busy || (!text.trim() && !pdfBase64)} onClick={submitDoc}>
            {busy ? "处理中…" : "交给系统处理"}
          </Button>
        </div>
      </section>

      {error && (
        <InlineNotification kind="error" lowContrast title="这一步没成" subtitle={error} />
      )}

      {session && (
        <section className="pmx-section">
          <h2>我看懂了这些</h2>
          <dl className="pmx-kv">
            <dt>标识</dt><dd className="pmx-mono">{session.understood.doi || (session.understood.accessions || []).join("、") || "没找到"}</dd>
            <dt>数据来源</dt><dd className="pmx-mono">{[...(session.understood.accessions || []), ...(session.understood.dataset_urls || [])].join("、") || "没找到"}</dd>
            <dt>算法</dt><dd>{(session.understood.algorithms || []).join("、") || "没找到"}</dd>
            <dt>报告数值</dt>
            <dd className="pmx-mono">
              {Object.keys(session.understood.reported || {}).length
                ? Object.entries(session.understood.reported).map(([k, v]) => `${k}=${v}`).join("、")
                : "没找到"}
            </dd>
          </dl>
        </section>
      )}

      {session?.next_question && (
        <section className="pmx-section">
          <h2>需要你回答（还剩 {session.questions_left} 个问题）</h2>
          <p>{session.next_question.question}</p>
          <div className="pmx-lock__form">
            <TextInput id="intake-answer" size="sm" labelText="你的回答" value={value}
                       onChange={(e) => setValue(e.target.value)}
                       onKeyDown={(e) => { if (e.key === "Enter") submitAnswer(); }} />
            <Button size="sm" disabled={busy || !value.trim()} onClick={submitAnswer}>
              回答
            </Button>
          </div>
        </section>
      )}

      {session && !session.next_question && (
        <section className="pmx-section">
          <h2>数据（要跑算法就得有数据）</h2>
          <p className="pmx-muted">
            粘一份带表头的数据（至少要有 USUBJID、TIME、CONC 三列）。系统会自己登记、质检、跑算法、对比。
          </p>
          <TextInput id="intake-dataset" size="sm" labelText="数据集名称" value={datasetCode}
                     onChange={(e) => setDatasetCode(e.target.value)} />
          <TextArea id="intake-csv" labelText="数据（CSV）" rows={5} value={csv}
                    onChange={(e) => setCsv(e.target.value)} />
        </section>
      )}

      {session && !session.next_question && (
        <section className="pmx-section">
          <h2>信息够了，接下来系统会做这些</h2>
          <ol className="pmx-guide__steps">
            {(session.plan || []).map((step) => (
              <li key={step.step}><strong>{step.desc}</strong></li>
            ))}
          </ol>
          <p className="pmx-muted">
            点「开始执行」后，系统会自己登记数据、跑质量校验、跑算法、与文档数值对比；
            任何一步失败都会停下来说明原因，最后停在需要你决定的地方（例如锁库要双签）。
          </p>
          <div className="pmx-actions">
            <Button size="sm" disabled={busy} onClick={runPlan}>
              {busy ? "执行中…" : "开始执行"}
            </Button>
          </div>

          {outcome && (
            <div className="pmx-result">
              <h3>执行结果</h3>
              <ol className="pmx-steps">
                {(outcome.steps || []).map((step, index) => (
                  <li key={`${step.step}-${index}`}>
                    <Tag type={step.status === "ok" ? "green"
                               : step.status === "skipped" ? "cool-gray" : "red"} size="sm">
                      {step.status === "ok" ? "完成" : step.status === "skipped" ? "跳过" : "失败"}
                    </Tag>
                    <span className="pmx-mono">{step.step}：{step.detail}</span>
                  </li>
                ))}
              </ol>
              {outcome.awaiting && (
                <div className="pmx-decision">
                  <strong>需要你决定：</strong>
                  <p>{outcome.awaiting.question}</p>
                  {(outcome.awaiting.options || []).map((option) => (
                    <Button key={option.value} size="sm" kind="tertiary"
                            onClick={() => onGoTo && onGoTo("datasets")}>
                      {option.label}
                    </Button>
                  ))}
                </div>
              )}
            </div>
          )}
        </section>
      )}
    </>
  );
}
