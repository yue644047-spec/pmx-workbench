import React, { useEffect, useState } from "react";
import { Button, InlineLoading, InlineNotification, Tag, TextArea } from "@carbon/react";
import { friendlyError, friendlyDetail } from "./messages.js";
import { authHeaders } from "./api.js";


// 模型库 + 控制流编辑器。
// 专业软件里模型是"可读可改的文本"（NONMEM 的 .ctl），不是一堆表单字段。
// 这里把文本放在主角位置，并在文本与模型定义不一致时明确提示「来源已变」。
export default function ModelView({ projectId }) {
  const [models, setModels] = useState(null);
  const [current, setCurrent] = useState("");
  const [text, setText] = useState("");
  const [meta, setMeta] = useState(null);
  const [message, setMessage] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const auth = authHeaders();
  const jsonAuth = { ...auth, "Content-Type": "application/json" };

  const loadLibrary = async () => {
    if (!projectId) return;
    const res = await fetch(`/api/v1/mod/library?project_id=${encodeURIComponent(projectId)}`,
                            { headers: auth });
    const body = await res.json();
    if (!res.ok) throw new Error(`${body.code || res.status}：${friendlyDetail(body.detail) || res.statusText}`);
    setModels(body.data);
    setCurrent((prev) => prev || (body.data[0]?.model_id ?? ""));
  };

  const loadCtl = async (modelId) => {
    if (!modelId) return;
    const res = await fetch(`/api/v1/mod/models/${modelId}/ctl`, { headers: auth });
    const body = await res.json();
    if (!res.ok) throw new Error(body.detail || res.statusText);
    setText(body.data.text || "");
    setMeta(body.data);
  };

  useEffect(() => {
    loadLibrary().catch((err) => setError(err.message));
  }, [projectId]);

  useEffect(() => {
    loadCtl(current).catch((err) => setError(err.message));
  }, [current]);

  const save = async () => {
    setBusy(true); setError(null); setMessage(null);
    try {
      const res = await fetch(`/api/v1/mod/models/${current}/ctl`, {
        method: "PUT", headers: jsonAuth, body: JSON.stringify({ text }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${friendlyDetail(body.detail) || res.statusText}`);
      setMessage(`已保存（哈希 ${body.data.ctl_hash.slice(0, 12)}…，${body.data.chars} 字符）`);
      await loadCtl(current);
    } catch (err) {
      setError(friendlyError(err.message));
    } finally {
      setBusy(false);
    }
  };

  if (error && !models) {
    return <InlineNotification kind="error" lowContrast title="读取模型库失败" subtitle={error} />;
  }
  if (!models) return <div className="pmx-loading"><InlineLoading description="读取模型库…" /></div>;
  if (models.length === 0) {
    return (
      <section className="pmx-section">
        <h2>模型库</h2>
        <p className="pmx-empty">
          还没有模型。模型要先挂在已锁库的数据集上；通过接口或后续的「新建模型」入口创建。
        </p>
      </section>
    );
  }

  const active = models.find((item) => item.model_id === current) || models[0];

  return (
    <>
      <section className="pmx-section">
        <h2>模型库（{models.length}）</h2>
        <table className="pmx-table">
          <thead>
            <tr><th>模型</th><th>名称</th><th>状态</th><th>数据集</th>
                <th>控制流</th><th>可复现</th><th>选择</th></tr>
          </thead>
          <tbody>
            {models.map((item) => (
              <tr key={item.model_id}
                  className={item.model_id === current ? "pmx-row is-selected" : "pmx-row"}>
                <td className="pmx-mono">{item.model}</td>
                <td>{item.name || "—"}</td>
                <td><Tag type="cool-gray" size="sm">{item.state}</Tag></td>
                <td className="pmx-mono">{item.dataset}</td>
                <td>{item.has_ctl ? <Tag type="green" size="sm">有</Tag>
                                  : <Tag type="gray" size="sm">无</Tag>}</td>
                <td>{item.reproducible ? "是" : "否"}</td>
                <td>
                  <button type="button" className="pmx-ws__chip"
                          onClick={() => setCurrent(item.model_id)}>
                    {item.model_id === current ? "已选择" : "编辑"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="pmx-section">
        <h2>控制流（{active.model}）</h2>
        <p className="pmx-muted">
          模型的可复现性靠这份文本 + 内容哈希保证。改了文本必须保存，否则此前的运行结果会被视为
          「来源已变」，不能继续当结论用。
        </p>
        {meta?.stale && (
          <InlineNotification kind="warning" lowContrast title="控制流与模型定义不一致"
                              subtitle="库里的文本被绕过接口修改过；请确认后重新保存，以刷新哈希。" />
        )}
        <TextArea id="ctl-text" labelText="控制流文本" rows={10} value={text}
                  onChange={(event) => setText(event.target.value)} />
        <div className="pmx-actions">
          <Button size="sm" disabled={busy || !text.trim()} onClick={save}>
            {busy ? "保存中…" : "保存控制流"}
          </Button>
          <span className="pmx-muted pmx-mono">
            当前哈希：{meta?.ctl_hash ? `${meta.ctl_hash.slice(0, 16)}…` : "（尚未保存）"}
          </span>
        </div>
        {message && (
          <div className="pmx-status-line">
            <Tag type="green" size="sm">成功</Tag>
            <span className="pmx-mono">{message}</span>
          </div>
        )}
        {error && <InlineNotification kind="error" lowContrast title="保存失败" subtitle={error} />}
      </section>
    </>
  );
}
