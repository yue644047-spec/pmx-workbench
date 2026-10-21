import React, { useState } from "react";
import { Button, InlineNotification, Tag, TextInput } from "@carbon/react";
import { changeOwnPassword, login } from "./auth.js";

// 登录：选身份 → 口令 → 换令牌。
// 已设置口令的账号必须校验；DEV 演示账号未设口令时可留空（服务端会注明来源）。
// 管理员设置的初始口令会强制先改口令，改完才发全权令牌。
const SEEDED = [
  { id: "admin", label: "系统管理员" },
  { id: "compliance.officer", label: "合规负责人（审阅人）" },
  { id: "u-dm", label: "数据管理员" },
  { id: "u-qa", label: "审阅人" },
  { id: "u-head", label: "批准人" },
  { id: "u-owner", label: "项目负责人" },
];

export default function LoginView({ onLoggedIn }) {
  const [userId, setUserId] = useState("admin");
  const [password, setPassword] = useState("");
  const [stage, setStage] = useState("login");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const data = await login(userId.trim(), password);
      if (data.must_change_password) {
        setStage("change");
        return;
      }
      if (onLoggedIn) onLoggedIn(data.user_id);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const submitChange = async () => {
    setError(null);
    if (newPassword !== confirmPassword) {
      setError("两次输入的新口令不一致");
      return;
    }
    setBusy(true);
    try {
      await changeOwnPassword(password, newPassword);
      if (onLoggedIn) onLoggedIn(userId.trim());
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="pmx-login">
      <div className="pmx-login__card">
        <h1>定量药理学工作台</h1>
        {stage === "login" ? (
          <>
            <p className="pmx-muted">
              先告诉我你是谁，再输入口令。已设置口令的账号必须填写；
              <strong>DEV 演示账号未设口令时可留空</strong>，服务端会在审计里标明来源。
            </p>
            <div className="pmx-login__list">
              {SEEDED.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={"pmx-login__item" + (userId === item.id ? " is-active" : "")}
                  onClick={() => setUserId(item.id)}
                >
                  <span>{item.label}</span>
                  <span className="pmx-mono pmx-muted">{item.id}</span>
                </button>
              ))}
            </div>
            <div className="pmx-form">
              <TextInput id="login-password" type="password" size="sm" labelText="口令"
                         value={password} onChange={(event) => setPassword(event.target.value)}
                         data-testid="login-password" />
            </div>
            <div className="pmx-login__actions">
              <Button size="sm" disabled={busy} onClick={submit} data-testid="login-submit">
                {busy ? "进入中…" : "以这个身份进入"}
              </Button>
              <Tag type="blue" size="sm">口令登录</Tag>
            </div>
          </>
        ) : (
          <>
            <p className="pmx-muted">
              这是管理员设置的初始口令，<strong>必须先改成你自己的口令</strong>才能进入工作台。
              口令至少 12 位，且包含至少两类字符。
            </p>
            <div className="pmx-form">
              <TextInput id="login-new-password" type="password" size="sm" labelText="新口令"
                         value={newPassword}
                         onChange={(event) => setNewPassword(event.target.value)}
                         data-testid="login-new-password" />
              <TextInput id="login-confirm-password" type="password" size="sm"
                         labelText="再次输入新口令" value={confirmPassword}
                         onChange={(event) => setConfirmPassword(event.target.value)} />
            </div>
            <div className="pmx-login__actions">
              <Button size="sm" disabled={busy} onClick={submitChange}
                      data-testid="login-change-submit">
                {busy ? "提交中…" : "设置新口令并进入"}
              </Button>
              <Tag type="yellow" size="sm">首次登录须改口令</Tag>
            </div>
          </>
        )}
        {error && (
          <InlineNotification kind="error" lowContrast title="进不去" subtitle={error} />
        )}
      </div>
    </div>
  );
}
