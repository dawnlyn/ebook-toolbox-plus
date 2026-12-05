import { useState, useEffect } from 'react';
import { API_BASE } from './api';

export default function SettingsPanel() {
  const [settings, setSettings] = useState({
    zlibrary_email: '',
    zlibrary_password: '',
    zlibrary_remix_userid: '',
    zlibrary_remix_userkey: ''
  });
  const [loading, setLoading] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [msg, setMsg] = useState('');

  useEffect(() => {
    fetch(`${API_BASE}/api/settings`)
      .then(res => res.json())
      .then(data => {
        setSettings({
          zlibrary_email: data.email || '',
          zlibrary_password: data.password || '',
          zlibrary_remix_userid: data.remix_userid || '',
          zlibrary_remix_userkey: data.remix_userkey || ''
        });
      });
  }, []);

  const handleSave = async () => {
    setLoading(true);
    try {
      await fetch(`${API_BASE}/api/settings`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify(settings)
      });
      setMsg('设置已保存');
      setTimeout(() => setMsg(''), 3000);
    } catch (e) {
      setMsg('保存失败！');
    }
    setLoading(false);
  };

  return (
    <section className="glass-panel">
      <h2 style={{ marginBottom: '1.5rem', fontSize: '1.5rem', color: '#f8fafc' }}>Z-Library 账户设置</h2>
      <div className="settings-form">
        <div className="form-group">
          <label>邮箱 (email)</label>
          <input 
            value={settings.zlibrary_email} 
            onChange={e => setSettings(s => ({...s, zlibrary_email: e.target.value}))} 
            placeholder="your_email@example.com" 
          />
        </div>
        <div className="form-group">
          <label>密码 (password)</label>
          <div style={{ position: 'relative', display: 'flex', alignItems: 'center' }}>
            <input
              type={showPassword ? 'text' : 'password'}
              value={settings.zlibrary_password}
              onChange={e => setSettings(s => ({...s, zlibrary_password: e.target.value}))}
              placeholder="••••••••"
              style={{ paddingRight: '2.6rem' }}
            />
            <button
              type="button"
              onClick={() => setShowPassword(v => !v)}
              aria-label={showPassword ? '隐藏密码' : '显示密码'}
              title={showPassword ? '隐藏密码' : '显示密码'}
              style={{
                position: 'absolute',
                right: '0.4rem',
                background: 'transparent',
                border: 'none',
                padding: '0.2rem',
                cursor: 'pointer',
                color: 'var(--text-secondary)',
                display: 'flex',
                alignItems: 'center',
                lineHeight: 1,
              }}
            >
              {showPassword ? (
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94" />
                  <path d="M1 1l22 22" />
                  <path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19" />
                  <path d="M14.12 14.12a3 3 0 1 1-4.24-4.24" />
                </svg>
              ) : (
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                  <circle cx="12" cy="12" r="3" />
                </svg>
              )}
            </button>
          </div>
        </div>
        <div className="form-group">
          <label>Remix User ID (备用)</label>
          <input 
            value={settings.zlibrary_remix_userid} 
            onChange={e => setSettings(s => ({...s, zlibrary_remix_userid: e.target.value}))} 
            placeholder="非必填" 
          />
        </div>
        <div className="form-group">
          <label>Remix User Key (备用)</label>
          <input 
            value={settings.zlibrary_remix_userkey} 
            onChange={e => setSettings(s => ({...s, zlibrary_remix_userkey: e.target.value}))} 
            placeholder="非必填" 
          />
        </div>
      </div>
      <div style={{ marginTop: '1.5rem', display: 'flex', alignItems: 'center', gap: '1rem' }}>
        <button onClick={handleSave} disabled={loading}>
          {loading ? '正在保存...' : '保存设置'}
        </button>
        {msg && <span style={{ color: msg.includes('失败') ? 'var(--danger-color)' : 'var(--success-color)', fontSize: '0.9rem' }}>{msg}</span>}
      </div>
    </section>
  );
}
