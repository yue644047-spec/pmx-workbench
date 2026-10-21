import React, { useEffect, useState } from "react";
import { Button, InlineLoading, InlineNotification, Tag, TextArea, TextInput } from "@carbon/react";
import { authHeaders } from "./api.js";
import { getUserId } from "./auth.js";


const STATE_TAG = {
  草稿: "gray",
  待复核: "yellow",
  待批准: "blue",
  已批准: "green",
  已归档: "green",
  已过期: "red",
  已作废: "red",
};

const TPL_TAG = {
  草稿: "gray",
  已复核: "blue",
  生效: "green",
  已替代: "red",
};

// 报告屏：模板版本 → 报告列表 → 内容预览 → 版本 diff → 电子签名 → 审批/归档。
// 重点：签名有效性由**服务端按签署范围重算**，界面只负责显示，不自己判定。
// 模板与预览是这一轮补的：以前只有一张状态表，批准人看不到正文就只能盲签。
export default function ReportView({ projectId }) {
  const [reports, setReports] = useState(null);
  const [current, setCurrent] = useState("");
  const [detail, setDetail] = useState(null);
  const [diff, setDiff] = useState(null);
  const [compare, setCompare] = useState("");
  const [signatures, setSignatures] = useState(null);
  const [templates, setTemplates] = useState(null);
  const [templateMeta, setTemplateMeta] = useState({});
  const [reauthCode, setReauthCode] = useState("");
  const [reviewOpinion, setReviewOpinion] = useState("");
  const [tplCode, setTplCode] = useState("PMX-REPORT");
  const [tplName, setTplName] = useState("临床药理报告模板");
  const [tplSections, setTplSections] = useState("摘要\n方法\n结果\n结论");
  const [error, setError] = useState(null);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);

  const auth = authHeaders();
  const jsonAuth = { ...auth, "Content-Type": "application/json" };

  const readJson = async (path) => {
    const res = await fetch(path, { headers: auth });
    const body = await res.json();
    if (!res.ok) throw new Error(body.code ? `${body.code}：${body.detail}` : `${res.status}：${res.statusText}`);
    return body;
  };

  const loadReports = async () => {
    if (!projectId) return;
    const body = await readJson(`/api/v1/rep/reports?project_id=${encodeURIComponent(projectId)}`);
    setReports(body.data);
    setCurrent((prev) => prev || (body.data[0]?.report_id ?? ""));
  };

  const loadTemplates = async () => {
    if (!projectId) return;
    const body = await readJson(`/api/v1/rep/templates?project_id=${encodeURIComponent(projectId)}`);
    setTemplates(body.data);
    setTemplateMeta(body.meta || {});
  };

  const loadSignatures = async (reportId) => {
    if (!reportId) return;
    setSignatures(await readJson(`/api/v1/rep/reports/${encodeURIComponent(reportId)}/signatures`));
  };

  useEffect(() => {
    if (!projectId) return;
    Promise.all([loadReports(), loadTemplates()]).catch((err) => setError(err.message));
  }, [projectId]);

  useEffect(() => {
    if (!current) { setDetail(null); return; }
    readJson(`/api/v1/rep/reports/${encodeURIComponent(current)}`)
      .then((body) => {
        setDetail(body.data);
        const previous = (reports || []).find(
          (item) => item.report_id === current && item.version > 1);
        setCompare(previous ? String(previous.version - 1) : "");
      })
      .catch((err) => setError(err.message));
    loadSignatures(current).catch((err) => setError(err.message));
  }, [current]);

  useEffect(() => {
    if (!current || !compare) { setDiff(null); return; }
    readJson(`/api/v1/rep/reports/${encodeURIComponent(current)}/diff?against=${encodeURIComponent(compare)}`)
      .then((body) => setDiff(body.data))
      .catch(() => setDiff(null));
  }, [current, compare]);

  const act = async (action, payload) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await fetch(`/api/v1/rep/reports/${encodeURIComponent(current)}/${action}`, {
        method: "POST", headers: jsonAuth, body: JSON.stringify(payload),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setMessage(action === "review" ? `已复核：${body.data.report_id ?? current}`
        : action === "approve" ? `已批准：${body.data.report_id ?? current}`
          : `已归档：${body.data.report_id ?? current}`);
      await loadReports();
      await loadSignatures(current);
      const refreshed = await readJson(`/api/v1/rep/reports/${encodeURIComponent(current)}`);
      setDetail(refreshed.data);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const draftTemplate = async () => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const sections = tplSections.split("\n").map((line) => line.trim())
        .filter(Boolean).map((title) => ({ title, hint: "" }));
      const res = await fetch("/api/v1/rep/templates", {
        method: "POST", headers: jsonAuth,
        body: JSON.stringify({ project_id: projectId, code: tplCode, name: tplName,
                               sections }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setMessage(`已起草模板 ${body.data.ref}`);
      await loadTemplates();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const actTemplate = async (templateId, action) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await fetch(`/api/v1/rep/templates/${encodeURIComponent(templateId)}/${action}`,
                              { method: "POST", headers: jsonAuth });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setMessage(action === "review" ? "已复核，等生效" : "模板已生效（旧版本标为已替代）");
      await loadTemplates();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (!projectId) {
    return (
      <section className="pmx-section">
        <h2>报告</h2>
        <p className="pmx-empty">先选一个项目：报告与模板都挂在项目下。</p>
      </section>
    );
  }

  if (!reports || !templates) {
    return <div className="pmx-loading"><InlineLoading description="读取报告与模板…" /></div>;
  }

  const report = reports.find((item) => item.report_id === current) || reports[0] || null;
  const seals = signatures?.data || [];
  const meta = signatures?.meta || {};
  const aiPending = (detail?.sections || []).filter(
    (section) => section.ai_drafted && !section.finalized);

  return (
    <>
      {error && (
        <InlineNotification kind="error" lowContrast title="操作被拒"
                            subtitle={`${error}（该区块单独降级）`} />
      )}
      {message && <InlineNotification kind="success" lowContrast title="已完成" subtitle={message} />}

      <section className="pmx-section">
        <h2>报告模板（{templates.length}）</h2>
        <p className="pmx-muted">
          模板只描述章节骨架，版本只增不改。同一编码同时只有一个「生效」版本；
          发布新版本会把旧版本标为「已替代」，历史报告仍指向它当时用的版本。
        </p>
        {templates.length === 0 ? (
          <p className="pmx-empty">还没有模板。先起草一版，再由另一个人复核，最后生效。</p>
        ) : (
          <div className="pmx-table-wrap">
            <table className="pmx-table" data-testid="template-list">
              <thead>
                <tr><th>模板</th><th>名称</th><th>版本</th><th>状态</th><th>章节</th>
                  <th>起草 / 复核</th><th>操作</th></tr>
              </thead>
              <tbody>
                {templates.map((item) => (
                  <tr key={item.template_id} className="pmx-row">
                    <td className="pmx-mono">{item.code}</td>
                    <td>{item.name || "—"}</td>
                    <td className="pmx-mono">v{item.version}</td>
                    <td><Tag type={TPL_TAG[item.state] || "cool-gray"} size="sm">{item.state}</Tag></td>
                    <td className="pmx-muted">
                      {(item.sections || []).map((section) => section.title).join(" / ") || "—"}
                    </td>
                    <td className="pmx-muted">{item.author} / {item.reviewer || "—"}</td>
                    <td>
                      {item.state === "草稿" && templateMeta.can_review && (
                        <button type="button" className="pmx-link"
                                onClick={() => actTemplate(item.template_id, "review")}>
                          复核
                        </button>
                      )}
                      {item.state === "已复核" && templateMeta.can_publish && (
                        <button type="button" className="pmx-link"
                                onClick={() => actTemplate(item.template_id, "publish")}>
                          生效
                        </button>
                      )}
                      {item.state === "生效" && <span className="pmx-muted">当前生效</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {templateMeta.can_write && (
          <div className="pmx-form pmx-template__form" data-testid="template-draft">
            <TextInput id="tpl-code" size="sm" labelText="模板编码" value={tplCode}
                       onChange={(event) => setTplCode(event.target.value)} />
            <TextInput id="tpl-name" size="sm" labelText="模板名称" value={tplName}
                       onChange={(event) => setTplName(event.target.value)} />
            <TextArea id="tpl-sections" labelText="章节（一行一个）" rows={4}
                      value={tplSections}
                      onChange={(event) => setTplSections(event.target.value)}
                      data-testid="template-sections" />
            <Button size="sm" disabled={busy} onClick={draftTemplate}
                    data-testid="template-draft-submit">起草新版本</Button>
          </div>
        )}
      </section>

      <section className="pmx-section">
        <h2>报告（{reports.length}）</h2>
        {reports.length === 0 ? (
          <p className="pmx-empty">
            还没有报告。报告来自分析结果：先过 QG5 复核，再生成报告，然后提交审批。
          </p>
        ) : (
          <div className="pmx-table-wrap">
            <table className="pmx-table" data-testid="report-list">
              <thead>
                <tr><th>报告</th><th>版本</th><th>状态</th><th>模板</th>
                  <th>字段</th><th>AI 待定稿</th><th>内容哈希</th><th>选择</th></tr>
              </thead>
              <tbody>
                {reports.map((item) => (
                  <tr key={item.report_id}
                      className={item.report_id === current ? "pmx-row is-selected" : "pmx-row"}>
                    <td className="pmx-mono">{item.report_id}</td>
                    <td className="pmx-mono">v{item.version}</td>
                    <td><Tag type={STATE_TAG[item.state] || "cool-gray"} size="sm">{item.state}</Tag></td>
                    <td className="pmx-mono">{item.template_version || "—"}</td>
                    <td className="pmx-mono">{item.fields}</td>
                    <td>
                      {item.ai_pending > 0
                        ? <Tag type="red" size="sm">{item.ai_pending} 段未定稿</Tag>
                        : <span className="pmx-muted">{item.ai_sections ? "已定稿" : "无"}</span>}
                    </td>
                    <td className="pmx-mono">{item.content_hash?.slice(0, 16)}…</td>
                    <td>
                      <Button size="sm" kind="ghost" onClick={() => setCurrent(item.report_id)}>
                        {item.report_id === current ? "已选择" : "选择"}
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {report && (
        <section className="pmx-section" data-testid="report-preview">
          <h2>内容预览：{report.report_id}@v{report.version}</h2>
          <p className="pmx-muted">
            预览来自服务端记录的报告取值与章节，不是界面另算的一份。每行都带 L3 溯源，
            改动任何一个数字，签名都会失效。
          </p>

          <h3>取值（{Object.keys(detail?.values || {}).length}）</h3>
          {detail ? (
            Object.keys(detail.values).length === 0 ? (
              <p className="pmx-empty">这份报告没有取值字段。</p>
            ) : (
              <div className="pmx-table-wrap">
                <table className="pmx-table" data-testid="preview-values">
                  <thead><tr><th>字段</th><th>取值</th><th>L3 溯源</th></tr></thead>
                  <tbody>
                    {Object.entries(detail.values).map(([field, value]) => (
                      <tr key={field}>
                        <td className="pmx-mono">{field}</td>
                        <td className="pmx-mono">{String(value)}</td>
                        <td className="pmx-mono pmx-muted">
                          {detail.provenance?.[field] || "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          ) : <InlineLoading description="读取内容…" />}

          <h3>章节（{detail?.sections?.length ?? 0}）</h3>
          {(detail?.sections || []).length === 0 ? (
            <p className="pmx-empty">这份报告没有正文段落。</p>
          ) : (
            <ol className="pmx-list">
              {detail.sections.map((section, index) => (
                <li key={`${report.report_id}-section-${index}`}>
                  {section.ai_drafted
                    ? <Tag type={section.finalized ? "green" : "red"} size="sm">
                        {section.finalized ? "AI 已定稿" : "AI 未定稿"}
                      </Tag>
                    : <Tag type="cool-gray" size="sm">人工</Tag>}
                  <span>{section.text || section.title || "（空段落）"}</span>
                  {section.model && <span className="pmx-muted">模型 {section.model}</span>}
                </li>
              ))}
            </ol>
          )}
          {aiPending.length > 0 && (
            <p className="pmx-warn" data-testid="preview-ai-pending">
              有 {aiPending.length} 段 AI 初稿未人工定稿，这份报告不能提交审批。
            </p>
          )}

          <h3>版本对比</h3>
          <div className="pmx-form">
            <TextInput id="report-compare" size="sm" labelText="对比基准（版本号）"
                       value={compare} onChange={(event) => setCompare(event.target.value)} />
          </div>
          {!compare && <p className="pmx-empty">给一个历史版本号，才能对比。</p>}
          {compare && !diff && <p className="pmx-muted">没有可对比的基准（版本不存在或属于别的项目）。</p>}
          {diff && (
            <div data-testid="report-diff">
              <p className="pmx-muted">
                {diff.base} → {diff.current}：{diff.changed_count} 个字段变化；
                模板 {diff.template.changed ? `从 ${diff.template.base} 改为 ${diff.template.current}` : "未变"}；
                章节 {diff.sections.changed ? "有变化" : "未变"}。
              </p>
              <table className="pmx-table">
                <thead><tr><th>字段</th><th>基准</th><th>当前</th><th>变化</th></tr></thead>
                <tbody>
                  {diff.fields.map((item) => (
                    <tr key={item.field}>
                      <td className="pmx-mono">{item.field}</td>
                      <td className="pmx-mono">{item.base === undefined ? "—" : String(item.base)}</td>
                      <td className="pmx-mono">{item.current === undefined ? "—" : String(item.current)}</td>
                      <td>
                        {item.change === "same" ? <span className="pmx-muted">不变</span>
                          : <Tag type={item.change === "changed" ? "red" : "blue"} size="sm">
                              {item.change === "changed" ? "已改" : item.change === "added" ? "新增" : "删除"}
                            </Tag>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {report && (
        <section className="pmx-section">
          <h2>电子签名（{seals.length}）</h2>
          <p className="pmx-muted">
            有效性由服务端按**签署范围**重算：报告批准比对报告内容；质量门双签比对门记录内容。
            内容一改，对应签名立即失效（§11.70）。
          </p>
          {seals.length === 0 ? (
            <p className="pmx-empty">这份报告还没有签名。</p>
          ) : (
            <table className="pmx-table">
              <thead>
                <tr><th>签署人</th><th>意图</th><th>范围</th><th>时间戳</th><th>有效性</th></tr>
              </thead>
              <tbody>
                {seals.map((seal) => (
                  <tr key={seal.signature_id}>
                    <td>{seal.name || seal.signer}</td>
                    <td>{seal.meaning}</td>
                    <td>{seal.scope === "gate" ? "质量门" : "报告"}</td>
                    <td className="pmx-mono">{seal.signed_at?.replace("T", " ").slice(0, 19)}</td>
                    <td>
                      {seal.valid
                        ? <Tag type="green" size="sm">有效</Tag>
                        : <span><Tag type="red" size="sm">失效</Tag>
                            <span className="pmx-muted"> {seal.invalid_reason}</span></span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {meta.current_hash && (
            <p className="pmx-muted pmx-mono">当前内容哈希：{meta.current_hash.slice(0, 32)}…（状态 {meta.state}）</p>
          )}
        </section>
      )}

      {report && (
        <section className="pmx-section">
          <h2>复核、批准与归档：{report.report_id}</h2>
          <p className="pmx-muted">
            复核人与批准人由**当前登录身份**（{getUserId() || "未登录"}）决定，不接受代填；
            两步都必须输入动态码（启用二次认证后）。复核与批准不能是同一个人。
          </p>
          {detail?.reviewed_by && (
            <p className="pmx-status-line" data-testid="report-reviewed-by">
              <Tag type="blue" size="sm">已复核</Tag>
              <span className="pmx-mono">
                {detail.reviewed_by} · {detail.reviewed_at?.replace("T", " ").slice(0, 19)}
                · {detail.review_opinion || "无意见"}
              </span>
            </p>
          )}
          <div className="pmx-lock__form">
            <TextInput id="rep-review-opinion" size="sm" labelText="复核意见（可空）"
                       value={reviewOpinion} onChange={(e) => setReviewOpinion(e.target.value)}
                       disabled={report.state !== "待复核"} />
            <TextInput id="rep-reauth" size="sm" labelText="动态码（启用二次认证后必填）"
                       value={reauthCode} onChange={(e) => setReauthCode(e.target.value)} />
            <Button size="sm" kind="tertiary"
                    disabled={busy || report.state !== "待复核"}
                    onClick={() => act("review", { opinion: reviewOpinion,
                                                   reauth_code: reauthCode.trim() })}>
              复核通过
            </Button>
            <Button size="sm" kind="secondary" /* 状态不对的按钮不该看起来可点 */
                    disabled={busy || report.state !== "待批准"}
                    onClick={() => act("approve", { signer_name: getUserId(),
                                                   reauth_code: reauthCode.trim() })}>
              批准
            </Button>
            <Button size="sm" disabled={busy || report.state !== "已批准"}
                    onClick={() => act("archive", {})}>
              归档
            </Button>
          </div>
          <p className="pmx-muted">
            复核需要「待复核」状态，批准需要「待批准」状态，归档需要「已批准」状态；
            当前状态为「{report.state}」，不适用的按钮已禁用。服务端仍会按状态机拒绝。
          </p>
        </section>
      )}
    </>
  );
}
