import { useCallback, useEffect, useState } from 'react';
import { API_BASE } from './api';

interface ServerConfig {
  email?: string;
  password?: string;
  remix_userid?: string;
  remix_userkey?: string;
  domain?: string;
  proxies?: string[];
  download_dir?: string;
  download_concurrency?: number;
  download_threads?: number;
}

const CONMIN = 1;
const CONMAX = 100;
const THMIN = 1;
const THMAX = 32;

export default function SettingsPage() {
  const [config, setConfig] = useState<ServerConfig>({});
  const [directory, setDirectory] = useState('');
  const [concurrency, setConcurrency] = useState('5');
  const [threads, setThreads] = useState('16');
  const [proxies, setProxies] = useState('');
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
      setThreads(String(payload.download_threads ?? 16));
      setProxies((payload.proxies ?? []).join(', '));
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
    const threadNumber = Number(threads);
    if (!Number.isFinite(threadNumber) || threadNumber < THMIN || threadNumber > THMAX) {
      setStatus(`线程数量需在 ${THMIN}-${THMAX} 之间。`);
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
          zlibrary_download_threads: Math.trunc(threadNumber),
          zlibrary_proxies: proxies.trim(),
        }),
      });
      const payload = (await response.json()) as {
        status?: string;
        download_concurrency?: number;
        download_threads?: number;
        proxies?: string[];
        error?: { code?: string; message?: string };
      };
      if (response.ok && payload.status === 'ok') {
        const count = (payload.proxies ?? []).length;
        setStatus(
          `已保存。并发 ${payload.download_concurrency ?? number}，` +
            `每本 ${payload.download_threads ?? threadNumber} 线程；` +
            `目录${directory.trim() ? `为 ${directory.trim()}` : '留空，将写入 output/zlibrary'}；` +
            `代理${count ? `${count} 个出口（修改后需重新登录）` : '留空，直连'}`
        );
        await load();
      } else {
        setStatus(payload.error?.message ? `${payload.error.code}：${payload.error.message}` : `保存失败：HTTP ${response.status}`);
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
        <label className="field" style={{ minWidth: 160 }}>
          <span>多线程下载：每本线程数（{THMIN}-{THMAX}）</span>
          <input
            type="number"
            min={THMIN}
            max={THMAX}
            value={threads}
            onChange={(event) => setThreads(event.target.value)}
          />
        </label>
        <label className="field" style={{ minWidth: 360 }}>
          <span>出口代理（逗号分隔，留空表示直连）</span>
          <input
            type="text"
            value={proxies}
            placeholder="需带协议前缀：http://… 或 socks5://…"
            onChange={(event) => setProxies(event.target.value)}
          />
        </label>
      </div>

      <div style={{ fontSize: '0.76rem', color: 'var(--text-secondary)', marginTop: '0.6rem' }}>
        线程数是单本书同时建立的连接数，总连接数为并发数乘以线程数。两项都对下一次入队生效，已在下载的任务不受影响。
        修改代理会重建客户端，需要重新登录。
        账户与站点在顶栏设置。
      </div>

      {status ? <div className="notice">{status}</div> : null}
    </section>
  );
}
