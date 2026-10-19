import React, { useState } from "react";
import { Button, InlineNotification, Tag } from "@carbon/react";
import { login } from "./auth.js";

// 登录：选「我是谁」→ 换令牌。
// 本版没有口令（见 gov/auth.py 的边界说明），所以这里把"没有口令"直接写在界面上，
// 不让人误以为这是一道安全门。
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
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const data = await login(userId.trim());
      if (onLoggedIn) onLoggedIn(data.user_id);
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
        <p className="pmx-muted">
          先告诉我你是谁。选一个身份即可进入——{""}
          <strong>本版没有口令</strong>，它只用于把同一台机器上的不同人区分开（例如双签要找两个人）。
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
        <div className="pmx-login__actions">
          <Button size="sm" disabled={busy} onClick={submit}>
            {busy ? "进入中…" : "以这个身份进入"}
          </Button>
          <Tag type="yellow" size="sm">无口令认证</Tag>
        </div>
        {error && (
          <InlineNotification kind="error" lowContrast title="进不去" subtitle={error} />
        )}
      </div>
    </div>
  );
}
