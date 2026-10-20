import React, { useEffect, useState } from "react";
import {
  Button,
  InlineLoading,
  InlineNotification,
  Tag,
  TextInput,
} from "@carbon/react";
import { authHeaders } from "./api.js";

// OCR/NER 复核队列（P1-FE-06）。
// 识别结果没有人工确认入口，等于白做。这一屏就是那个入口：
// 低置信度排前面，逐项确认/修正/驳回，整单复核完才能定稿成数据集。
const STATUS_TAG = {
  待复核: "yellow",
  已确认: "green",
  已修正: "blue",
  已驳回: "red",
};

export default function OcrView({ projectId }) {
  const [jobs, setJobs] = useState(null);
  const [meta, setMeta] = useState(null);
  const [detail, setDetail] = useState(null);
  const [jobId, setJobId] = useState("");
  const [corrections, setCorrections] = useState({});
  const [datasetCode, setDatasetCode] = useState("DS-OCR");
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const loadJobs = () => {
    if (!projectId) return;
    fetch(`/api/v1/ext/scans?project_id=${encodeURIComponent(projectId)}`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
        return body;
      })
      .then((body) => {
        setJobs(body.data || []);
        setMeta(body.meta || null);
      })
      .catch((err) => setError(`读取复核队列失败：${err.message}`));
  };

  const loadDetail = (jobId) => {
    fetch(`/api/v1/ext/scans/${encodeURIComponent(jobId)}`, { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
        return body;
      })
      .then((body) => setDetail(body.data))
      .catch((err) => setError(`读取明细失败：${err.message}`));
  };

  useEffect(() => {
    setDetail(null);
    setJobId("");
    loadJobs();
  }, [projectId]);

  const decide = async (fieldId, decision) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(
        `/api/v1/ext/scans/${jobId}/fields/${fieldId}/decide`, {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ decision, value: corrections[fieldId] || "" }),
        });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setNotice(`第 ${fieldId} 项已${decision}`);
      loadDetail(jobId);
      loadJobs();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const finalize = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(`/api/v1/ext/scans/${jobId}/finalize`, {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ dataset_code: datasetCode }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setNotice(`整单已定稿：${JSON.stringify(body.data)}`);
      loadJobs();
      loadDetail(jobId);
    } catch (err) {
      setError(`定稿被拒：${err.message}`);
    } finally {
      setBusy(false);
    }
  };

  if (!projectId) {
    return (
      <section className="pmx-section">
        <h2>识别复核</h2>
        <p className="pmx-empty">先选一个项目：待复核项是按项目归集的。</p>
      </section>
    );
  }

  return (
    <section className="pmx-section">
      <h2>识别复核</h2>
      <p className="pmx-muted">
        扫描件与文献抽取的结果都要人看过才能进标准层。字段按置信度从低到高排，
        先看最可疑的；复核人不能是抽取任务的发起人（四眼）。
      </p>

      {error && (
        <InlineNotification kind="error" lowContrast title="操作被拒"
                            subtitle={`${error}（该区块单独降级）`} />
      )}
      {notice && <InlineNotification kind="success" lowContrast title="已完成" subtitle={notice} />}

      {meta && (
        <p className={meta.over_threshold ? "pmx-warn" : "pmx-muted"}
           data-testid="ocr-backlog">
          待复核字段 {meta.pending_fields} 项（积压阈值 {meta.backlog_threshold}）
          {meta.over_threshold ? "——已超阈值，请安排复核人力" : ""}
        </p>
      )}

      {!jobs && <div className="pmx-loading"><InlineLoading description="读取复核队列…" /></div>}

      {jobs && jobs.length === 0 && (
        <p className="pmx-empty">
          还没有待复核任务。任务由「提交扫描件/文献抽取」产生；本版暂不支持从界面直接上传 PDF，
          需要在服务端路径提交后再回到这里复核。
        </p>
      )}

      {jobs && jobs.length > 0 && (
        <div className="pmx-table-wrap">
          <table className="pmx-table" data-testid="ocr-jobs">
            <thead>
              <tr>
                <th>任务</th><th>文档类型</th><th>发起人</th>
                <th>字段（待复核/总）</th><th>最低置信度</th><th>创建时间</th><th>操作</th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((job) => (
                <tr key={job.job_id} className={"pmx-row" + (job.job_id === jobId ? " is-selected" : "")}>
                  <td className="pmx-mono">{job.job_id}</td>
                  <td>{job.document_type || "—"}</td>
                  <td className="pmx-mono">{job.initiator || "—"}</td>
                  <td className="pmx-mono">{`${job.fields.pending} / ${job.fields.total}`}</td>
                  <td className="pmx-mono">{job.min_confidence.toFixed(2)}</td>
                  <td className="pmx-mono">{job.created_at.replace("T", " ").slice(0, 19)}</td>
                  <td>
                    <button type="button" className="pmx-link"
                            onClick={() => { setJobId(job.job_id); loadDetail(job.job_id); }}>
                      打开复核
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {detail && (
        <div data-testid="ocr-detail">
          <h3>任务 {detail.job.job_id}（{detail.job.document_type || "未分类"}）</h3>
          <p className="pmx-muted">
            识别器 {detail.job.recognizer || "—"}；数据分级 {detail.job.data_class}；
            发起人 {detail.job.initiator || "—"}（复核人必须另有其人）。
          </p>
          <div className="pmx-table-wrap">
            <table className="pmx-table" data-testid="ocr-fields">
              <thead>
                <tr>
                  <th>字段</th><th>识别值</th><th>单位</th><th>置信度</th>
                  <th>状态</th><th>修正值</th><th>操作</th>
                </tr>
              </thead>
              <tbody>
                {detail.fields.map((field) => (
                  <tr key={field.field_id} className="pmx-row">
                    <td>{field.name}</td>
                    <td className="pmx-mono">{field.value}</td>
                    <td>{field.unit || "—"}</td>
                    <td className="pmx-mono">{field.confidence.toFixed(2)}</td>
                    <td>
                      <Tag type={STATUS_TAG[field.status] || "cool-gray"} size="sm">
                        {field.status}
                      </Tag>
                    </td>
                    <td>
                      <TextInput id={`fix-${field.field_id}`} size="sm" labelText=""
                                 value={corrections[field.field_id] ?? ""}
                                 placeholder={field.value}
                                 onChange={(event) => setCorrections(
                                   (prev) => ({ ...prev, [field.field_id]: event.target.value }))} />
                    </td>
                    <td>
                      <div className="pmx-inline">
                        <button type="button" className="pmx-link" disabled={busy}
                                onClick={() => decide(field.field_id, "确认")}>确认</button>
                        <button type="button" className="pmx-link" disabled={busy}
                                onClick={() => decide(field.field_id, "修正")}>修正</button>
                        <button type="button" className="pmx-link" disabled={busy}
                                onClick={() => decide(field.field_id, "驳回")}>驳回</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <h3>整单定稿</h3>
          <p className="pmx-muted">
            所有字段都处理完后，把结果落成数据集。还有待复核项时服务端会拒绝——这是有意的。
          </p>
          <div className="pmx-inline" data-testid="ocr-finalize">
            <TextInput id="ocr-dataset-code" size="sm" labelText="目标数据集编码"
                       value={datasetCode} onChange={(event) => setDatasetCode(event.target.value)} />
            <Button size="sm" disabled={busy} onClick={finalize}>定稿为数据集</Button>
          </div>
        </div>
      )}
    </section>
  );
}
