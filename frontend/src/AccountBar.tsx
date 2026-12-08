import { useCallback, useEffect, useState } from 'react';
import { API_BASE, ZLIB_DOMAINS, zlibRequest } from './api';
import type { ZlibDomain } from './api';

interface AccountBarProps {
  domain: ZlibDomain;
  onDomainChange: (next: ZlibDomain) => void;
  onLoginState: (logged: boolean, profile: Record<string, unknown> | null) => void;
  logged: boolean;
}

interface Settings {
  zlibrary_email: string;
  zlibrary_password: string;
  zlibrary_remix_userid: string;
  zlibrary_remix_userkey: string;
}

interface Quota {
  daily_amount?: number;
  daily_allowed?: number;
  daily_remaining?: number;
  source?: string;
}

const EMPTY: Settings = {
  zlibrary_email: '',
  zlibrary_password: '',
  zlibrary_remix_userid: '',
  zlibrary_remix_userkey: '',
};

export default function AccountBar({ domain, onDomainChange, onLoginState, logged }: AccountBarProps) {
  const [settings, setSettings] = useState<Settings>(EMPTY);
  const [reveal, setReveal] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<{ text: string; bad: boolean } | null>(null);
  const [quota, setQuota] = useState<Quota | null>(null);

  useEffect(() => {
    fetch(`${API_BASE}/api/settings`)
      .then((response) => response.json())
      .then((data: Record<string, string>) => {
        setSettings({
          zlibrary_email: data.email ?? '',
          zlibrary_password: data.password ?? '',
          zlibrary_remix_userid: data.remix_userid ?? '',
          zlibrary_remix_userkey: data.remix_userkey ?? '',
        });
      })
      .catch(() => setNote({ text: '读取本地配置失败', bad: true }));
  }, []);

  const flash = (text: string, bad = false) => {
    setNote({ text, bad });
    setTimeout(() => setNote(null), 4000);
  };

  const loadQuota = useCallback(async () => {
    setBusy('quota');
    try {
      const payload = await zlibRequest('/api/zlib/limits', { domain });
      if (payload.ok) {
        setQuota((payload.limits as Quota) ?? null);
      } else {
        flash(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '配额读取失败'}`, true);
      }
    } catch (error) {
      flash(`配额请求失败：${String(error)}`, true);
    } finally {
      setBusy(null);
    }
  }, [domain]);

  // 挂载时静默问一次登录态：上一次存下的身份 cookie 还有效，就不用再点登录。
  // 只问这一次；问不通也不重试，等用户手动登录。
  useEffect(() => {
    if (logged) return undefined;
    let alive = true;
    queueMicrotask(() => {
      void (async () => {
        try {
          const payload = await zlibRequest('/api/zlib/session', {});
          if (!alive || !payload.ok || !payload.logged_in) return;
          onLoginState(true, (payload.profile as Record<string, unknown>) ?? null);
          void loadQuota();
        } catch {
          // 后端或代理还没起来就算了
        }
      })();
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [logged, loadQuota]);

  const patch = (key: keyof Settings, value: string) => {
    setSettings((prev) => ({ ...prev, [key]: value }));
  };

  const save = async () => {
    setBusy('save');
    try {
      const response = await fetch(`${API_BASE}/api/settings`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(settings),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      flash('已写入 .env');
    } catch (error) {
      flash(`保存失败：${String(error)}`, true);
    } finally {
      setBusy(null);
    }
  };

  const login = async () => {
    setBusy('login');
    try {
      const response = await fetch(`${API_BASE}/api/zlib/login`, { method: 'POST' });
      const payload = await response.json();
      if (payload.ok) {
        onLoginState(true, payload);
        const saved = Boolean(payload.remix_userkey_present);
        flash(
          saved ? '登录成功，身份已存到本地，重启后端不用再登录' : '登录成功，但站点没返回 userkey，这次登录态存不住',
          !saved
        );
        void loadQuota();
      } else {
        onLoginState(false, null);
        setQuota(null);
        flash(payload.error?.message ?? '登录失败', true);
      }
    } catch (error) {
      onLoginState(false, null);
      flash(`登录请求失败：${String(error)}`, true);
    } finally {
      setBusy(null);
    }
  };

  const logout = async () => {
    setBusy('logout');
    try {
      await fetch(`${API_BASE}/api/zlib/logout`, { method: 'POST' });
    } catch {
      /* 本地状态仍需清理 */
    }
    onLoginState(false, null);
    setQuota(null);
    setBusy(null);
    flash('已登出');
  };

  const percent = quota && quota.daily_allowed
    ? Math.min(100, Math.round(((quota.daily_amount ?? 0) / quota.daily_allowed) * 100))
    : 0;

  return (
    <section className="glass-panel top-bar">
      <div className="fields">
        <label className="field">
          <span>邮箱</span>
          <input value={settings.zlibrary_email} onChange={(event) => patch('zlibrary_email', event.target.value)} />
        </label>
        <label className="field pw">
          <span>密码</span>
          <input
            type={reveal ? 'text' : 'password'}
            value={settings.zlibrary_password}
            onChange={(event) => patch('zlibrary_password', event.target.value)}
          />
          <button
            type="button"
            className="eye"
            onClick={() => setReveal((value) => !value)}
            aria-label={reveal ? '隐藏密码' : '显示密码'}
            title={reveal ? '隐藏密码' : '显示密码'}
          >
            {reveal ? (
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94" />
                <path d="M1 1l22 22" />
                <path d="M14.12 14.12a3 3 0 1 1-4.24-4.24" />
              </svg>
            ) : (
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                <circle cx="12" cy="12" r="3" />
              </svg>
            )}
          </button>
        </label>
        <label className="field">
          <span>站点</span>
          <select value={domain} onChange={(event) => onDomainChange(event.target.value as ZlibDomain)}>
            {ZLIB_DOMAINS.map((choice) => (
              <option key={choice} value={choice}>
                {choice}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Remix User ID（暂未使用）</span>
          <input value={settings.zlibrary_remix_userid} disabled placeholder="由登录自动获取" />
        </label>
        <label className="field">
          <span>Remix User Key（暂未使用）</span>
          <input value={settings.zlibrary_remix_userkey} disabled placeholder="由登录自动获取" />
        </label>
      </div>

      <div className="actions">
        {quota ? (
          <div
            className="quota"
            title={`当日已用 ${quota.daily_amount ?? 0} / ${quota.daily_allowed ?? 0}，剩余 ${quota.daily_remaining ?? 0}；来源 ${quota.source === 'eapi' ? 'eAPI' : 'HTML'}`}
          >
            <div className="bar">
              <i style={{ width: `${percent}%` }} />
            </div>
            <span className="num">
              {quota.daily_amount ?? 0}/{quota.daily_allowed ?? 0}
            </span>
            <button
              type="button"
              style={{ padding: '0.2rem 0.5rem', fontSize: '0.72rem' }}
              onClick={() => void loadQuota()}
              disabled={busy !== null}
            >
              {busy === 'quota' ? '读取中…' : '刷新配额'}
            </button>
          </div>
        ) : null}
        {note ? (
          <span style={{ fontSize: '0.76rem', color: note.bad ? 'var(--danger-color)' : 'var(--success-color)' }}>
            {note.text}
          </span>
        ) : null}
        <span
          className={`login-state ${logged ? 'ok' : 'off'}`}
          title={logged ? '身份来自上次保存的登录态，重启后端后自动恢复' : '未登录：点「登录」后身份会存到本地，重启不必再登'}
        >
          {logged ? '已登录' : '未登录'}
        </span>
        <button type="button" onClick={login} disabled={busy !== null}>
          {busy === 'login' ? '登录中…' : '登录'}
        </button>
        <button type="button" onClick={logout} disabled={busy !== null || !logged}>
          {busy === 'logout' ? '登出中…' : '登出'}
        </button>
        <button type="button" onClick={save} disabled={busy !== null}>
          {busy === 'save' ? '保存中…' : '保存设置'}
        </button>
      </div>
    </section>
  );
}
