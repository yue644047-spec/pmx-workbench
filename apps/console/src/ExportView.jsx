import React, { useEffect, useState } from "react";
import {
  Button,
  InlineLoading,
  InlineNotification,
  Select,
  SelectItem,
  Tag,
  TextInput,
} from "@carbon/react";
import { authHeaders } from "./api.js";

// 数据集导出（P1-FE-04）。导出是交付动作：每一包都要能回答
// 「谁、什么时候、导了哪一版、干什么用」，所以用途必填、台账可查、包可校验。
export default function ExportView({ projectId }) {
  const [datasets, setDatasets] = useState([]);
  const [ledger, setLedger] = useState(null);
  const [datasetKey, setDatasetKey] = useState("");
  const [format, setFormat] = useState("csv");
  const [purpose, setPurpose] = useState("内部评审");
  const [limit, setLimit] = useState("");
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const loadDatasets = () => {
    if (!projectId) return;
    fetch(`/api/v1/dat/datasets?project_id=${encodeURIComponent(projectId)}`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        return body;
      })
      .then((body) => {
        const rows = body.data || [];
        setDatasets(rows);
        setDatasetKey((current) => current || (rows[0] ? rows[0].dataset : ""));
      })
      .catch((err) => setError(`读取数据集失败：${err.message}`));
  };

  const loadLedger = () => {
    if (!projectId) return;
    fetch(`/api/v1/dat/exports?project_id=${encodeURIComponent(projectId)}`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        return body;
      })
      .then((body) => setLedger(body.data || []))
      .catch((err) => setError(`读取导出台账失败：${err.message}`));
  };

  useEffect(() => { loadDatasets(); loadLedger(); }, [projectId]);

  const runExport = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const [code, version] = datasetKey.split("@");
      const res = await fetch(`/api/v1/dat/datasets/${encodeURIComponent(code)}/exports`, {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ project_id: projectId, purpose,
                               format, version: Number(version || 1),
                               limit: limit ? Number(limit) : null }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setNotice(`导出完成：${body.data.rows} 行，sha256 ${body.data.content_hash.slice(0, 12)}…`);
      loadLedger();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const download = async (exportId) => {
    setError(null);
    try {
      const res = await fetch(`/api/v1/dat/exports/${exportId}/download`, { headers: authHeaders() });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      }
      const hashOk = res.headers.get("X-Hash-OK");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `export-${exportId}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      setNotice(hashOk === "true" ? "下载完成，内容哈希一致" : "下载完成，但哈希不一致——请立即排查");
    } catch (err) {
      setError(`下载失败：${err.message}`);
    }
  };

  const call = async (path, done) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(path, { method: "POST", headers: authHeaders() });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setNotice(done(body.data));
      loadLedger();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (!projectId) {
    return (
      <section className="pmx-section">
        <h2>导出数据</h2>
        <p className="pmx-empty">先选一个项目：导出台账是按项目记的。</p>
      </section>
    );
  }

  return (
    <section className="pmx-section">
      <h2>导出数据</h2>
      <p className="pmx-muted">
        导出是交付动作，每一包都要能回答「谁、什么时候、导了哪一版、干什么用」。
        只有**已锁库**的版本可以导出；用途必填，包内容冻结后要改只能重新导出。
      </p>

      {error && (
        <InlineNotification kind="error" lowContrast title="导出被拒"
                            subtitle={`${error}（该区块单独降级）`} />
      )}
      {notice && <InlineNotification kind="success" lowContrast title="已完成" subtitle={notice} />}

      <div className="pmx-form pmx-export__form" data-testid="export-form">
        <Select id="export-dataset" size="sm" labelText="数据集（只列已锁库版本）"
                value={datasetKey} onChange={(event) => setDatasetKey(event.target.value)}>
          {datasets.length === 0 && <SelectItem value="" text="（没有可导出的数据集）" />}
          {datasets.map((item) => (
            <SelectItem key={item.dataset} value={item.dataset}
                        text={`${item.dataset}${item.locked ? " · 已锁库" : " · 未锁库"}`} />
          ))}
        </Select>
        <Select id="export-format" size="sm" labelText="格式" value={format}
                onChange={(event) => setFormat(event.target.value)}>
          <SelectItem value="csv" text="CSV（内部评审）" />
          <SelectItem value="xpt" text="XPT（SAS Transport v5）" />
        </Select>
        <TextInput id="export-purpose" size="sm" labelText="用途（必填，进导出台账）"
                   value={purpose} onChange={(event) => setPurpose(event.target.value)} />
        <TextInput id="export-limit" size="sm" labelText="行数上限（留空=全部）"
                   value={limit} onChange={(event) => setLimit(event.target.value)} />
        <Button size="sm" disabled={busy || !datasetKey || !purpose} onClick={runExport}
                data-testid="export-submit">导出</Button>
      </div>

      <h3>导出台账</h3>
      {!ledger && <div className="pmx-loading"><InlineLoading description="读取导出台账…" /></div>}
      {ledger && ledger.length === 0 && (
        <p className="pmx-empty">还没有导出记录。上面的表单导出一次，台账就会多一行。</p>
      )}
      {ledger && ledger.length > 0 && (
        <div className="pmx-table-wrap">
          <table className="pmx-table" data-testid="export-ledger">
            <thead>
              <tr>
                <th>数据集</th><th>格式</th><th>行数</th><th>用途</th>
                <th>操作人</th><th>时间</th><th>内容哈希</th><th>操作</th>
              </tr>
            </thead>
            <tbody>
              {ledger.map((row) => (
                <tr key={row.id} className="pmx-row">
                  <td className="pmx-mono">{row.dataset}</td>
                  <td>{row.format}</td>
                  <td className="pmx-mono">{row.rows}</td>
                  <td>{row.purpose}</td>
                  <td className="pmx-mono">{row.actor}</td>
                  <td className="pmx-mono">{row.at.replace("T", " ").slice(0, 19)}</td>
                  <td className="pmx-mono">{row.content_hash.slice(0, 12)}…</td>
                  <td>
                    <div className="pmx-inline">
                      <button type="button" className="pmx-link"
                              data-testid="export-download"
                              onClick={() => download(row.id)}>下载</button>
                      <button type="button" className="pmx-link"
                              onClick={() => call(`/api/v1/dat/exports/${row.id}/verify`,
                                                  (data) => data.message)}>校验</button>
                      <button type="button" className="pmx-link"
                              onClick={() => call(`/api/v1/dat/exports/${row.id}/re-export`,
                                                  (data) => `已重新导出：${data.export_id}`)}>
                        重新导出
                      </button>
                    </div>
                    {row.supersedes && (
                      <div><Tag type="gray" size="sm">替代 {row.supersedes}</Tag></div>
                    )}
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
