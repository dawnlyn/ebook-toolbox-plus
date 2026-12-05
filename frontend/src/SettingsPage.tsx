import { useCallback, useEffect, useState } from 'react';
import { API_BASE } from './api';

interface ServerConfig {
  email?: string;
  password?: string;
  remix_userid?: string;
  remix_userkey?: string;
  domain?: string;
  download_dir?: string;
  download_concurrency?: number;
}

const CONMIN = 1;
const CONMAX = 100;

export default function SettingsPage() {
  const [config, setConfig] = useState<ServerConfig>({});
  const [directory, setDirectory] = useState('');
  const [concurrency, setConcurrency] = useState('5');
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    try {
      const response = await fetch(`${API_BASE}/api/settings`);
      const payload = (await response.json()) as ServerConfig;
      setConfig(payload);
      setDirectory(String(payload.download_dir ?? ''));
      setConcurrency(String(payload.download_concurrency ?? 5));
    } catch (error) {
      setStatus(`读取配置失败：${String(error)}`);
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) void load();
    });
    return () => {
      alive = false;
    };
  }, [load]);

  const save = async () => {
    const number = Number(concurrency);
    if (!Number.isFinite(number) || number < CONMIN || number > CONMAX) {
      setStatus(`并发数量需在 ${CONMIN}-${CONMAX} 之间。`);
      return;
    }

    setBusy(true);
    try {
      const response = await fetch(`${API_BASE}/api/settings`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          zlibrary_email: config.email ?? '',
          zlibrary_password: config.password ?? '',
          zlibrary_remix_userid: config.remix_userid ?? '',
          zlibrary_remix_userkey: config.remix_userkey ?? '',
          zlibrary_download_dir: directory.trim(),
          zlibrary_download_concurrency: Math.trunc(number),
        }),
      });
      const payload = (await response.json()) as { status?: string; download_concurrency?: number };
      if (response.ok && payload.status === 'ok') {
        setStatus(
          `已保存。并发 ${payload.download_concurrency ?? number}；` +
            `目录${directory.trim() ? `为 ${directory.trim()}` : '留空，将写入 output/zlibrary'}`
        );
        await load();
      } else {
        setStatus(`保存失败：HTTP ${response.status}`);
      }
    } catch (error) {
      setStatus(`保存请求失败：${String(error)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="glass-panel" style={{ padding: '1.4rem' }}>
      <div className="page-head">
        <h2>设置</h2>
        <div style={{ display: 'flex', gap: '0.5rem' }}>
          <button type="button" onClick={() => void load()} disabled={busy}>
            刷新
          </button>
          <button type="button" onClick={() => void save()} disabled={busy}>
            保存设置
          </button>
        </div>
      </div>

      <div className="filters">
        <label className="field" style={{ minWidth: 360 }}>
          <span>下载目录（留空则写入 output/zlibrary）</span>
          <input
            type="text"
            value={directory}
            placeholder="E:/zth/books"
            onChange={(event) => setDirectory(event.target.value)}
          />
        </label>
        <label className="field" style={{ minWidth: 160 }}>
          <span>并发下载数量（{CONMIN}-{CONMAX}）</span>
          <input
            type="number"
            min={CONMIN}
            max={CONMAX}
            value={concurrency}
            onChange={(event) => setConcurrency(event.target.value)}
          />
        </label>
      </div>

      <div style={{ fontSize: '0.76rem', color: 'var(--text-secondary)', marginTop: '0.6rem' }}>
        并发数对下一次入队生效，已在下载的任务不受影响。账户与站点在顶栏设置。
      </div>

      {status ? <div className="notice">{status}</div> : null}
    </section>
  );
}
