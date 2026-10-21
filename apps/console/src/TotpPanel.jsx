import React, { useEffect, useState } from "react";
import { Button, InlineLoading, InlineNotification, Tag, TextInput } from "@carbon/react";
import { authHeaders } from "./api.js";

// 二次认证（TOTP）：启用后签署动作必须当场输入动态码。
// 不引入二维码库：直接给出密钥与 otpauth URI，用户可手动录入认证器。
export default function TotpPanel({ onClose }) {
  const [me, setMe] = useState(null);
  const [enrollment, setEnrollment] = useState(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    const res = await fetch("/api/v1/auth/me", { headers: authHeaders() });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
    setMe(body.data);
  };

  useEffect(() => { load().catch((err) => setError(err.message)); }, []);

  const enroll = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch("/api/v1/auth/totp/enroll", {
        method: "POST", headers: authHeaders({ "Content-Type": "application/json" }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setEnrollment(body.data);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const activate = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await fetch("/api/v1/auth/totp/activate", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ code: code.trim() }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || res.statusText}`);
      setEnrollment(null);
      setCode("");
      setNotice("二次认证已启用：下一次签署需要输入动态码");
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="pmx-section" data-testid="totp-panel">
      <div className="pmx-section__head">
        <h2>二次认证</h2>
        <Button size="sm" kind="ghost" onClick={onClose}>关闭</Button>
      </div>
      <p className="pmx-muted">
        电子签名要求两个不同组件。启用后，锁库与报告批准都会要求输入动态码；
        动态码不能重复使用。DEV 环境未启用时不强制，VAL/PROD 下未启用将无法签署。
      </p>

      {error && <InlineNotification kind="error" lowContrast title="操作失败"
                                    subtitle={`${error}（该区块单独降级）`} />}
      {notice && <InlineNotification kind="success" lowContrast title="已完成"
                                     subtitle={notice} />}

      {!me && !error && <div className="pmx-loading"><InlineLoading description="读取状态…" /></div>}

      {me && me.totp_enabled && (
        <p className="pmx-status-line">
          <Tag type="green" size="sm">已启用</Tag>
          <span className="pmx-muted">
            设备丢失时请联系管理员重置（重置会清除密钥，需要重新绑定）。
          </span>
        </p>
      )}

      {me && !me.totp_enabled && !enrollment && (
        <div className="pmx-actions">
          <Button size="sm" disabled={busy} onClick={enroll} data-testid="totp-enroll">
            启用二次认证
          </Button>
          <span className="pmx-muted">需先设置登录口令。</span>
        </div>
      )}

      {enrollment && (
        <>
          <p className="pmx-warn">
            密钥只显示这一次：请录入认证器（或扫描 otpauth URI），再输入当前动态码完成激活。
          </p>
          <dl className="pmx-kv">
            <dt>密钥</dt><dd className="pmx-mono">{enrollment.secret}</dd>
            <dt>otpauth</dt><dd className="pmx-mono">{enrollment.otpauth_uri}</dd>
          </dl>
          <div className="pmx-form">
            <TextInput id="totp-code" size="sm" labelText="当前动态码（6 位）"
                       value={code} onChange={(event) => setCode(event.target.value)}
                       data-testid="totp-code" />
            <Button size="sm" disabled={busy || code.trim().length !== 6}
                    onClick={activate} data-testid="totp-activate">
              激活
            </Button>
          </div>
        </>
      )}
    </section>
  );
}
