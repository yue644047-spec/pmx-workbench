import React, { useState } from "react";
import { Button, InlineNotification, Tag, TextArea, TextInput } from "@carbon/react";
import { friendlyError, friendlyDetail } from "./messages.js";

const DEV_USER = "admin";

// 写流程：粘贴/选择 CSV → 上传导入 → 登记 L0 → 质量校验
// 每一步的错误都原样显示（业务拒绝 409 带原因），不吞错、不假装成功。
export default function ImportPanel({ projectId, onRegistered }) {
  const [datasetCode, setDatasetCode] = useState("DS-NEW-01");
  const [csv, setCsv] = useState("USUBJID,TIME,CONC,DOSE\nS1,0,0.00,100\nS1,1,8.2,100\nS1,4,5.1,100\nS1,8,2.8,100\n");
  const [steps, setSteps] = useState([]);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [fileName, setFileName] = useState("");

  // 选文件：CSV 按文本读（保留原编码与中文），用户不用再粘贴文本
  const pickFile = async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    setFileName(file.name);
    setError(null);
    // 用 file.text() 而不是 arrayBuffer→二进制字符串：后者会把 UTF-8 字节
    // 摊成 Latin-1 字符，中文表头直接变乱码（P0-6）
    setCsv(await file.text());
    if (!datasetCode || datasetCode === "DS-NEW-01") {
      setDatasetCode(file.name.replace(/\.[^.]+$/, "").toUpperCase().replace(/[^A-Z0-9\-]/g, "-").slice(0, 24));
    }
  };

  // 文本 → base64：先按 UTF-8 编成字节，再分块转，避免 btoa(unescape(encodeURIComponent(...)))
  // 对非 ASCII 字节做二次编码（P0-6）
  const toBase64 = (text) => {
    const bytes = new TextEncoder().encode(text);
    let binary = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
    }
    return btoa(binary);
  };

  const push = (text) => setSteps((prev) => [...prev, text]);
  const call = async (url, options) => {
    const res = await fetch(url, options);
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(`${body.code || res.status}：${friendlyDetail(body.detail) || res.statusText}`);
    return body;
  };

  const run = async () => {
    setBusy(true);
    setError(null);
    setSteps([]);
    try {
      // 1) 上传导入
      const base64 = toBase64(csv);
      const imported = await call("/api/v1/ext/imports/upload", {
        method: "POST",
        headers: { "X-User-Id": DEV_USER, "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: projectId, filename: `${datasetCode}.csv`,
                               content_base64: base64, kind: "csv" }),
      });
      push(`导入成功：${imported.data.status}，sha256 ${imported.data.sha256.slice(0, 12)}…`);

      // 2) 登记 L0
      const registered = await call("/api/v1/dat/datasets", {
        method: "POST",
        headers: { "X-User-Id": DEV_USER, "Content-Type": "application/json" },
        body: JSON.stringify({ dataset_code: datasetCode, project_id: projectId, layer: "L0",
                               domain: "RAW", source_object_key: imported.data.object_key }),
      });
      push(`已登记：${registered.data.dataset}`);

      // 3) 质量校验（行数据从服务端预览接口取，不让浏览器自己编）
      const [code, version] = registered.data.dataset.split("@");
      const preview = await call(`/api/v1/dat/datasets/${code}/preview`, {
        method: "POST",
        headers: { "X-User-Id": DEV_USER, "Content-Type": "application/json" },
        // allow_unlocked：刚登记的数据集尚未锁库，预览需显式允许未冻结版本
        body: JSON.stringify({ project_id: projectId, version: Number(version || 1),
                               allow_unlocked: true }),
      });
      const qc = await call("/api/v1/ext/qc", {
        method: "POST",
        headers: { "X-User-Id": DEV_USER, "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: projectId, dataset_code: datasetCode,
                               rows: preview.data.rows,
                               spec: { required: ["USUBJID", "TIME", "CONC"] } }),
      });
      push(`质量校验：${qc.data.passed ? "通过" : "未通过"}（报告 ${qc.data.report_id}）`);
      if (onRegistered) onRegistered();
    } catch (err) {
      setError(friendlyError(err.message));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="pmx-import">
      <h3>导入与质量校验</h3>
      <p className="pmx-muted">
        上传 → 登记 L0 → 质量校验。三步都走同一套服务端逻辑；任何一步被业务拒绝都会原样显示原因。
      </p>
      <div className="pmx-file-row">
        <label className="cds--btn cds--btn--sm cds--btn--tertiary" htmlFor="dataset-file">
          选择我的数据文件（CSV）
        </label>
        <input id="dataset-file" type="file" accept=".csv,text/csv" onChange={pickFile}
               style={{ display: "none" }} />
        <span className="pmx-muted">{fileName ? `已选择：${fileName}` : "还没有选文件"}</span>
      </div>
      <TextInput id="new-dataset-code" size="sm" labelText="数据集名称（自动填好，可改）"
                 value={datasetCode} onChange={(event) => setDatasetCode(event.target.value)} />
      <TextArea id="new-dataset-csv" labelText="CSV 内容" rows={4} value={csv}
                onChange={(event) => setCsv(event.target.value)} />
      <div className="pmx-actions">
        <Button size="sm" disabled={busy || !datasetCode || !csv} onClick={run}>
          {busy ? "执行中…" : "上传并校验"}
        </Button>
      </div>
      <ol className="pmx-steps">
        {steps.map((text) => (
          <li key={text}>
            <Tag type="green" size="sm">完成</Tag>
            <span className="pmx-mono">{text}</span>
          </li>
        ))}
      </ol>
      {error && (
        <InlineNotification kind="error" lowContrast title="流程被拒" subtitle={error} />
      )}
    </div>
  );
}
