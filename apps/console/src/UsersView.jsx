import React, { useEffect, useState } from "react";
import {
  Button,
  InlineLoading,
  InlineNotification,
  Select,
  SelectItem,
  Tag,
  TextArea,
} from "@carbon/react";
import { authHeaders } from "./api.js";

// 用户与角色管理（P1-FE-02）。
// 以前加人、分配角色只能直接调接口；合规检查第一问就是「现在谁能干什么」。
// 权限矩阵改的是**全平台**权限，必须走起草 → 复核 → 生效，且生效会整体替换旧集合。
export default function UsersView({ projects }) {
  const [users, setUsers] = useState(null);
  const [systemRoles, setSystemRoles] = useState([]);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const [target, setTarget] = useState("");
  const [role, setRole] = useState("建模科学家");
  const [scope, setScope] = useState("global");
  const [projectId, setProjectId] = useState("");

  const [matrix, setMatrix] = useState(null);
  const [entries, setEntries] = useState("");

  const loadUsers = () => {
    fetch("/api/v1/gov/users", { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
        return body;
      })
      .then((body) => {
        setUsers(body.data || []);
        setSystemRoles(body.meta?.system_roles || []);
        setTarget((current) => current || body.data?.[0]?.user_id || "");
      })
      .catch((err) => setError(err.message));
  };

  const loadMatrix = () => {
    fetch("/api/v1/gov/matrix", { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
        return body;
      })
      .then((body) => {
        const versions = body.data || [];
        setMatrix({ active: body.meta?.active, versions,
                    latest: versions.length ? versions[0].version : null });
        const active = (body.meta?.active_entries || []).map((item) => ({
          role: item.role, capability: item.capability, effect: item.effect,
        }));
        setEntries(JSON.stringify(active, null, 2));
      })
      .catch((err) => setError(err.message));
  };

  useEffect(() => { loadUsers(); loadMatrix(); }, []);

  const call = async (path, options, done) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch(path, { headers: authHeaders({ "Content-Type": "application/json" }),
                                     ...options });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setNotice(done);
      loadUsers();
      loadMatrix();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const grant = () => call(`/api/v1/gov/users/${encodeURIComponent(target)}/roles`,
    { method: "POST", body: JSON.stringify({ role, scope, project_id: scope === "project" ? projectId : "" }) },
    `已把「${role}」授予 ${target}`);

  const revoke = (userId, roleName) => call(
    `/api/v1/gov/users/${encodeURIComponent(userId)}/roles?role=${encodeURIComponent(roleName)}`,
    { method: "DELETE" }, `已撤销 ${userId} 的「${roleName}」`);

  const disable = (userId) => call(`/api/v1/gov/users/${encodeURIComponent(userId)}/disable`,
    { method: "POST" }, `已停用 ${userId}`);

  const draftMatrix = () => {
    let parsed;
    try {
      parsed = JSON.parse(entries);
    } catch (err) {
      setError(`矩阵内容不是合法 JSON：${err.message}`);
      return;
    }
    call("/api/v1/gov/matrix", { method: "POST", body: JSON.stringify({ entries: parsed }) },
         "已起草新版本，等另一个人复核");
  };

  const activeVersion = matrix?.active;

  return (
    <section className="pmx-section">
      <h2>用户与角色</h2>
      <p className="pmx-muted">
        这里回答两个问题：现在谁在这个平台上、各是什么角色；以及每个角色能做什么。
        角色有互斥约束（编制、复核、批准不能是同一人），授予时服务端会拒绝冲突组合。
      </p>

      {error && (
        <InlineNotification kind="error" lowContrast title="操作被拒"
                            subtitle={`${error}（该区块单独降级）`} />
      )}
      {notice && <InlineNotification kind="success" lowContrast title="已完成" subtitle={notice} />}

      {!users && <div className="pmx-loading"><InlineLoading description="读取用户名单…" /></div>}

      {users && (
        <>
          <h3>用户名单（{users.length}）</h3>
          <div className="pmx-table-wrap">
            <table className="pmx-table" data-testid="users-table">
              <thead>
                <tr>
                  <th>账号</th>
                  <th>姓名</th>
                  <th>部门</th>
                  <th>状态</th>
                  <th>角色</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {users.map((user) => (
                  <tr key={user.user_id} className="pmx-row">
                    <td className="pmx-mono">{user.user_id}</td>
                    <td>{user.display_name || "—"}</td>
                    <td>{user.department || "—"}</td>
                    <td>
                      {user.active
                        ? <Tag type="green" size="sm">在岗</Tag>
                        : <Tag type="red" size="sm">已停用</Tag>}
                    </td>
                    <td>
                      {user.roles.length === 0 ? <span className="pmx-muted">无</span> : user.roles.map((item) => (
                        <div key={`${user.user_id}-${item.role}-${item.project_id}`} className="pmx-role-line">
                          <Tag type="cool-gray" size="sm">{item.role}</Tag>
                          <span className="pmx-muted">
                            {item.scope === "project" ? `项目 ${item.project_id}` : "全局"}
                          </span>
                          <button type="button" className="pmx-link"
                                  onClick={() => revoke(user.user_id, item.role)}>
                            撤销
                          </button>
                        </div>
                      ))}
                    </td>
                    <td>
                      <div className="pmx-inline">
                        <button type="button" className="pmx-link"
                                onClick={() => setTarget(user.user_id)}>
                          选为授予对象
                        </button>
                        {user.active && (
                          <button type="button" className="pmx-link"
                                  onClick={() => disable(user.user_id)}>
                            停用
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <h3>分配角色</h3>
          <div className="pmx-form pmx-users__grant" data-testid="user-role-grant">
            <Select id="grant-user" size="sm" labelText="账号" value={target}
                    onChange={(event) => setTarget(event.target.value)}>
              {users.map((user) => (
                <SelectItem key={user.user_id} value={user.user_id}
                            text={`${user.user_id}（${user.display_name || "—"}）`} />
              ))}
            </Select>
            <Select id="grant-role" size="sm" labelText="角色" value={role}
                    onChange={(event) => setRole(event.target.value)}>
              {systemRoles.map((name) => (
                <SelectItem key={name} value={name} text={name} />
              ))}
            </Select>
            <Select id="grant-scope" size="sm" labelText="范围" value={scope}
                    onChange={(event) => setScope(event.target.value)}>
              <SelectItem value="global" text="全局" />
              <SelectItem value="project" text="单个项目" />
            </Select>
            {scope === "project" && (
              <Select id="grant-project" size="sm" labelText="项目" value={projectId}
                      onChange={(event) => setProjectId(event.target.value)}>
                <SelectItem value="" text="（选择项目）" />
                {(projects || []).map((item) => (
                  <SelectItem key={item.id} value={item.id} text={item.name} />
                ))}
              </Select>
            )}
            <Button size="sm" disabled={busy || !target} onClick={grant}
                    data-testid="user-grant-submit">授予</Button>
          </div>

          <h3>权限矩阵（当前生效：{activeVersion ?? "无"}）</h3>
          <p className="pmx-warn" data-testid="matrix-warning">
            注意：生效的新版本会**整体替换**旧权限集，不是增量。少写一条，对应角色就真的失去这项能力。
            改完必须由另一个人复核，未经复核不可生效。
          </p>

          {matrix?.versions?.length > 0 && (
            <ul className="pmx-list" data-testid="matrix-versions">
              {matrix.versions.map((item) => (
                <li key={item.version}>
                  <Tag type={item.status === "approved" ? "green" : "gray"} size="sm">
                    {item.status_text}
                  </Tag>
                  <span className="pmx-mono">v{item.version}</span>
                  <span className="pmx-muted">起草 {item.author || "—"} / 复核 {item.reviewer || "—"}</span>
                </li>
              ))}
            </ul>
          )}

          <TextArea id="matrix-entries" labelText="矩阵内容（JSON 数组，每条 {role, capability, effect}）"
                    rows={10} value={entries} onChange={(event) => setEntries(event.target.value)}
                    data-testid="matrix-entries" />
          <div className="pmx-actions">
            <Button size="sm" disabled={busy} onClick={draftMatrix}
                    data-testid="matrix-draft">起草新版本</Button>
            <Button size="sm" kind="tertiary" disabled={busy || !matrix?.latest}
                    onClick={() => call(`/api/v1/gov/matrix/${matrix.latest}/review`, { method: "POST" },
                                        "已复核，等生效")}
                    data-testid="matrix-review">复核最新版本</Button>
            <Button size="sm" kind="tertiary" disabled={busy || !matrix?.latest}
                    onClick={() => call(`/api/v1/gov/matrix/${matrix.latest}/publish`, { method: "POST" },
                                        "新版本已生效")}
                    data-testid="matrix-publish">生效</Button>
          </div>
        </>
      )}
    </section>
  );
}
