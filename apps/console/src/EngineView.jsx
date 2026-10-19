import React, { useEffect, useState } from "react";
import {
  Button,
  InlineLoading,
  InlineNotification,
  Tag,
  TextArea,
} from "@carbon/react";

const DEV_USER = "admin";

// 第五屏：引擎目录与任务提交（P1-1.5.1）
// 只读目录 + 一次调度调用；调度会写审计，不在本屏做任何数据修改。
export default function EngineView() {
  const [catalog, setCatalog] = useState(null);
  const [error, setError] = useState(null);
  const [selected, setSelected] = useState("qsp@1.0.0");
  const [params, setParams] = useState('{"dose": 50.0, "t_end": 200.0}');
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetch("/api/v1/engine/catalog", { headers: { "X-User-Id": DEV_USER } })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
        return body;
      })
      .then((body) => setCatalog(body.data))
      .catch((err) => setError(err.message));
  }, []);

  const submit = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      let parsed;
      try {
        parsed = JSON.parse(params);
      } catch (parseError) {
        throw new Error(`参数不是合法 JSON：${parseError.message}`);
      }
      const entry = (catalog || []).find((item) => item.engine === selected);
      const res = await fetch("/api/v1/engine/tasks", {
        method: "POST",
        headers: { "X-User-Id": DEV_USER, "Content-Type": "application/json" },
        body: JSON.stringify({
          task_id: `console-${Date.now()}`,
          task_type: entry?.task_types?.[0] || "QSP",
          engine_ref: selected,
          dataset_ref: "console-adhoc",
          params: parsed,
        }),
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

  if (error) {
    return (
      <InlineNotification kind="error" lowContrast title="引擎接口失败"
                          subtitle={`${error}（本区块单独降级）`} />
    );
  }
  if (!catalog) {
    return <div className="pmx-loading"><InlineLoading description="读取引擎目录…" /></div>;
  }

  return (
    <>
      <section className="pmx-section">
        <h2>引擎目录（{catalog.length}）</h2>
        <p className="pmx-muted">
          注册即声明能力与输入输出契约；「已验证」表示该引擎通过了对应基准验证。调度会写审计记录。
        </p>
        <table className="pmx-table">
          <thead>
            <tr>
              <th>引擎</th>
              <th>任务类型</th>
              <th>内核</th>
              <th>资源</th>
              <th>状态</th>
              <th>提交</th>
            </tr>
          </thead>
          <tbody>
            {catalog.map((item) => (
              <tr key={item.engine} className={selected === item.engine ? "pmx-row is-selected" : "pmx-row"}>
                <td className="pmx-mono">{item.engine}</td>
                <td>{item.task_types.join("、")}</td>
                <td className="pmx-mono">{item.kernel_build}</td>
                <td className="pmx-mono">
                  {item.resource.cpu}C / {item.resource.memory_gb}G
                  {item.resource.gpu ? " / GPU" : ""}
                </td>
                <td>
                  {item.verified
                    ? <Tag type="green" size="sm">已验证</Tag>
                    : <Tag type="red" size="sm">未验证</Tag>}
                  {item.disabled && <Tag type="red" size="sm">停用</Tag>}
                </td>
                <td>
                  <Button size="sm" kind="ghost" onClick={() => setSelected(item.engine)}>
                    {selected === item.engine ? "已选择" : "选择"}
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="pmx-section">
        <h2>提交任务：{selected}</h2>
        <TextArea id="engine-params" labelText="参数（JSON）" value={params}
                  onChange={(event) => setParams(event.target.value)} rows={3} />
        <div className="pmx-actions">
          <Button size="sm" disabled={busy} onClick={submit}>
            {busy ? "执行中…" : "提交任务"}
          </Button>
          <span className="pmx-muted">参数按各引擎的输入契约填写；非法参数会被拒绝，不会静默失败。</span>
        </div>
        {result && (
          <div className="pmx-result">
            <h3>执行结果</h3>
            {/* 注意：Tag 渲染成 div，不能放进 p（非法嵌套会让 React 报 hydration 错） */}
            <div className="pmx-status-line">
              <span>状态：</span>
              {result.status === "成功"
                ? <Tag type="green" size="sm">成功</Tag>
                : <Tag type="red" size="sm">{result.status}</Tag>}
              <span className="pmx-mono pmx-muted">任务 {result.task_id}</span>
            </div>
            <pre className="pmx-pre">{JSON.stringify(result.parameters, null, 2)}</pre>
            {result.diagnostics?.error && (
              <InlineNotification kind="error" lowContrast title="执行失败"
                                  subtitle={result.diagnostics.error} />
            )}
            <p className="pmx-muted">
              复现三要素未随本次临时任务填充：归档前必须由调用方补齐，平台不会替你假装「可复现」。
            </p>
          </div>
        )}
      </section>
    </>
  );
}
