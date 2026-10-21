// 登录与令牌：会话内保存令牌，并在 fetch 这一层统一注入
// 只在一处接线，避免每个页面各自拼 header（漏一个就变成"自称 admin"）。
const TOKEN_KEY = "pmx.token";
const USER_KEY = "pmx.user";

export function getToken() {
  try {
    return sessionStorage.getItem(TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function getUserId() {
  try {
    return sessionStorage.getItem(USER_KEY) || "";
  } catch {
    return "";
  }
}

export function setSession(token, userId) {
  try {
    sessionStorage.setItem(TOKEN_KEY, token);
    sessionStorage.setItem(USER_KEY, userId);
  } catch {
    // 隐私模式下可能写不进去：不阻断，只是刷新后要重新登录
  }
}

export function clearSession() {
  try {
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(USER_KEY);
  } catch {
    // 忽略
  }
}

export async function login(userId, password = "") {
  const res = await fetch("/api/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId, password }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(`${body.code || res.status}：${body.detail || body.title || res.statusText}`);
  }
  setSession(body.data.token, body.data.user_id);
  return body.data;
}

// 首次登录/管理员重置后：必须改口令，改完换发全权令牌
export async function changeOwnPassword(oldPassword, newPassword) {
  const res = await fetch("/api/v1/auth/password", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${getToken()}` },
    body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(`${body.code || res.status}：${body.detail || body.title || res.statusText}`);
  }
  setSession(body.data.token, body.data.user_id);
  return body.data;
}

export async function logout() {
  const token = getToken();
  clearSession();
  if (!token) return;
  try {
    await fetch("/api/v1/auth/logout", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    });
  } catch {
    // 登出失败不影响本地清理
  }
}

// 统一给所有请求带上令牌；有令牌时**删掉** X-User-Id
// （留着它等于告诉服务端「我也可以是 admin」，登录成 u-dm 也会被当成别人，P0-5）
export function installFetchAuth() {
  if (window.__pmxFetchAuthInstalled) return;
  window.__pmxFetchAuthInstalled = true;
  const original = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const token = getToken();
    const headers = new Headers(init.headers || {});
    if (token) {
      if (!headers.has("Authorization")) {
        headers.set("Authorization", `Bearer ${token}`);
      }
      headers.delete("X-User-Id");
    }
    return original(input, { ...init, headers });
  };
}
