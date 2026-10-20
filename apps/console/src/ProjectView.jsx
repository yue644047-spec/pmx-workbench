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

// 项目成员、配额与归档（P1-FE-03）。
// 项目是工作台的第一层对象，但以前成员只能在接口里加、配额只能调接口、
// 归档没有入口。这一屏把「谁能进这个项目、并发给多少、项目到哪一步」放到一处。
// 写权限与读权限分开：审阅人看得到成员与状态，但改不了。
const TRANSITION_LABEL = {
  进行中: "开始进行",
  锁定: "锁定项目",
  归档: "归档（只读）",
};

export default function ProjectView({ projectId }) {
  const [data, setData] = useState(null);
  const [meta, setMeta] = useState({});
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);

  const [memberId, setMemberId] = useState("");
  const [role, setRole] = useState("建模科学家");
  const [quota, setQuota] = useState("1");
  const [reason, setReason] = useState("");

  useEffect(() => {
    if (!projectId) { setData(null); return; }
    fetch(`/api/v1/prj/projects/${encodeURIComponent(projectId)}/admin`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
        return body;
      })
      .then((body) => {
        setData(body.data);
        setMeta(body.meta || {});
        setQuota(String(body.data.quota ?? 1));
        setError(null);
      })
      .catch((err) => { setError(err.message); setData(null); });
  }, [projectId, version]);

  const call = async (path, options, done) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(path, {
        ...options,
        headers: authHeaders({ "Content-Type": "application/json" }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || body.title || res.statusText}`);
      setNotice(done);
      setVersion((value) => value + 1);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const addMember = () => call(
    `/api/v1/prj/projects/${encodeURIComponent(projectId)}/members`,
    { method: "POST", body: JSON.stringify({ user_id: memberId, role }) },
    `已把「${role}」授予 ${memberId}`);

  const removeMember = (userId, roleName) => call(
    `/api/v1/prj/projects/${encodeURIComponent(projectId)}/members?user_id=${encodeURIComponent(userId)}&role=${encodeURIComponent(roleName)}`,
    { method: "DELETE" }, `已撤销 ${userId} 的「${roleName}」`);

  const saveQuota = () => call(
    `/api/v1/run/projects/${encodeURIComponent(projectId)}/quota`,
    { method: "POST", body: JSON.stringify({ max_running: Number(quota) }) },
    `并发配额已设为 ${quota}`);

  const transition = (target) => {
    let note = "";
    if (target === "归档") {
      if (!reason.trim()) {
        setError("归档必须填写原因：归档后整个项目只读，且不能直接解冻。");
        return;
      }
      note = reason.trim();
    } else if (!window.confirm(`确定要把项目切换到「${target}」吗？`)) {
      return;
    }
    call(`/api/v1/prj/projects/${encodeURIComponent(projectId)}/transition`,
         { method: "POST", body: JSON.stringify({ target, reason: note }) },
         `项目状态已更新为「${target}」`);
  };

  if (!projectId) {
    return (
      <section className="pmx-section">
        <h2>项目成员与配额</h2>
        <p className="pmx-empty">先选一个项目：成员、配额与归档都挂在项目下。</p>
      </section>
    );
  }

  if (!data && !error) {
    return <div className="pmx-loading"><InlineLoading description="读取项目信息…" /></div>;
  }

  return (
    <section className="pmx-section" data-testid="project-admin">
      <h2>项目成员与配额</h2>
      <p className="pmx-muted">
        成员就是「在这个项目范围内持有某个角色的人」。角色有互斥约束（编制、复核、批准不能同一人），
        冲突组合会被服务端拒绝并给出冲突对。
      </p>

      {error && (
        <InlineNotification kind="error" lowContrast title="操作被拒"
                            subtitle={`${error}（该区块单独降级）`} />
      )}
      {notice && <InlineNotification kind="success" lowContrast title="已完成" subtitle={notice} />}

      {data && (
        <>
          <div className="pmx-section__head">
            <h3>{data.name}</h3>
            <span>
              <Tag type="cool-gray" size="sm">{data.code}</Tag>{" "}
              <Tag type={data.read_only ? "red" : "blue"} size="sm">{data.state}</Tag>{" "}
              <Tag type={data.qg0_state === "已放行" ? "green" : "yellow"} size="sm">
                QG0 {data.qg0_state}
              </Tag>
              {!data.can_manage && <Tag type="gray" size="sm">只读</Tag>}
            </span>
          </div>

          {data.read_only && (
            <InlineNotification kind="warning" lowContrast title="项目已归档"
                                subtitle="归档项目只读：不能再加成员、改配额或变更状态（解冻须走变更控制）。" />
          )}

          <dl className="pmx-kv">
            <dt>适应症</dt><dd>{data.indication || "—"}</dd>
            <dt>法规辖区</dt><dd>{data.region || "—"}</dd>
            <dt>数据分级</dt><dd>{data.data_class || "—"}</dd>
            <dt>项目负责人</dt><dd className="pmx-mono">{data.owner_id || "—"}</dd>
            <dt>合规责任人</dt><dd className="pmx-mono">{data.compliance_owner_id || "—"}</dd>
            {data.archived_at && (<><dt>归档时间</dt><dd className="pmx-mono">{data.archived_at}</dd></>)}
          </dl>

          <h3>成员（{data.members.length}）</h3>
          <div className="pmx-table-wrap">
            <table className="pmx-table" data-testid="project-members">
              <thead>
                <tr>
                  <th>账号</th>
                  <th>姓名</th>
                  <th>角色</th>
                  <th>状态</th>
                  <th>授予人</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {data.members.length === 0 && (
                  <tr><td colSpan={6} className="pmx-muted">
                    还没有项目成员。项目负责人需要先被加进来，才能锁库与提交任务。
                  </td></tr>
                )}
                {data.members.map((item) => (
                  <tr key={`${item.user_id}-${item.role}`} className="pmx-row">
                    <td className="pmx-mono">{item.user_id}</td>
                    <td>{item.display_name || "—"}</td>
                    <td><Tag type="cool-gray" size="sm">{item.role}</Tag></td>
                    <td>
                      {item.active
                        ? <Tag type="green" size="sm">在岗</Tag>
                        : <Tag type="red" size="sm">已停用</Tag>}
                    </td>
                    <td className="pmx-mono">{item.granted_by || "—"}</td>
                    <td>
                      {data.can_manage && !data.read_only ? (
                        <button type="button" className="pmx-link"
                                onClick={() => removeMember(item.user_id, item.role)}>
                          撤销
                        </button>
                      ) : <span className="pmx-muted">—</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {data.can_manage && !data.read_only && (
            <>
              <h3>添加成员</h3>
              <div className="pmx-form" data-testid="project-member-add">
                <Select id="member-user" size="sm" labelText="账号" value={memberId}
                        onChange={(event) => setMemberId(event.target.value)}>
                  <SelectItem value="" text="（选择账号）" />
                  {(meta.candidates || []).map((user) => (
                    <SelectItem key={user.user_id} value={user.user_id}
                                text={`${user.user_id}（${user.display_name || "—"}）`} />
                  ))}
                </Select>
                <Select id="member-role" size="sm" labelText="项目角色" value={role}
                        onChange={(event) => setRole(event.target.value)}>
                  {(meta.system_roles || []).map((name) => (
                    <SelectItem key={name} value={name} text={name} />
                  ))}
                </Select>
                <Button size="sm" disabled={busy || !memberId} onClick={addMember}
                        data-testid="project-member-submit">加入项目</Button>
              </div>
            </>
          )}

          <h3>并发配额</h3>
          <p className="pmx-muted">
            单项目同时最多跑几个任务。超过配额不是拒绝，而是排队——项目之间按配额公平轮转。
          </p>
          <div className="pmx-form" data-testid="project-quota">
            <TextInput id="project-quota-input" type="number" size="sm" min={1}
                       labelText="最大并发任务数" value={quota}
                       onChange={(event) => setQuota(event.target.value)}
                       disabled={!data.can_manage || data.read_only || busy} />
            <Button size="sm" disabled={!data.can_manage || data.read_only || busy}
                    onClick={saveQuota}>保存配额</Button>
          </div>

          <h3>项目状态</h3>
          <p className="pmx-muted">
            状态只能沿「草稿 → 进行中 → 锁定 → 归档」向前走；归档后只读，解冻须走变更控制。
          </p>
          <div className="pmx-actions" data-testid="project-transition">
            {data.allowed_transitions.length === 0 && (
              <span className="pmx-muted">当前状态没有可执行的流转。</span>
            )}
            {data.allowed_transitions.map((target) => (
              <Button key={target} size="sm"
                      kind={target === "归档" ? "danger" : "tertiary"}
                      disabled={!data.can_manage || busy}
                      onClick={() => transition(target)}
                      data-testid={`project-transition-${target}`}>
                {TRANSITION_LABEL[target] || target}
              </Button>
            ))}
          </div>
          {data.allowed_transitions.includes("归档") && data.can_manage && (
            <TextInput id="project-archive-reason" size="sm"
                       labelText="归档原因（归档必填）" value={reason}
                       onChange={(event) => setReason(event.target.value)}
                       data-testid="project-archive-reason" />
          )}
        </>
      )}
    </section>
  );
}
