import { useCallback, useEffect, useRef, useState } from 'react';
import {
  clearDownloads,
  fetchDownloads,
  fixDownloadNames,
  formatBytes,
  formatSpeed,
  formatStamp,
  progressPercent,
  retryDownloads,
  STATUS_LABELS,
  stopDownloads,
} from './api';
import type { DownloadList, DownloadRecord } from './api';

const POLL_MS = 1000;
const LIVE_STATUSES = new Set(['queued', 'downloading']);
// 下载入队时就按「标题 (作者)」命名了，修复按钮先收起来；需要时把这个开关打开即可
const SHOW_FIX_NAMES = false;

interface Props {
  logged: boolean;
  active: boolean;
}

export default function DownloadsPage({ logged, active }: Props) {
  const [records, setRecords] = useState<DownloadRecord[]>([]);
  const [running, setRunning] = useState(0);
  const [limit, setLimit] = useState(5);
  const [directory, setDirectory] = useState('');
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [intervalText, setIntervalText] = useState('10');
  const [autoRetry, setAutoRetry] = useState(false);

  const load = useCallback(async () => {
    const payload: DownloadList = await fetchDownloads();
    if (!payload.ok) {
      setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '读取失败'}`);
      return;
    }
    setRecords((payload.records as DownloadRecord[]) ?? []);
    setRunning(Number(payload.running ?? 0));
    setLimit(Number(payload.limit ?? 5));
    setDirectory(String(payload.download_dir ?? ''));
  }, []);

  // 进度页必须反映当下：首次进入与每次切回本页都重新读取，空闲时不做后台轮询
  useEffect(() => {
    if (!active) return undefined;
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) void load();
    });
    return () => {
      alive = false;
    };
  }, [active, load]);

  // 有任务在跑时自动轮询进度；空闲后停止，之后靠刷新按钮
  useEffect(() => {
    if (!running) return undefined;
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [running, load]);

  const clear = async (scope?: string) => {
    setBusy(true);
    try {
      const payload = await clearDownloads(scope);
      if (payload.ok) {
        const removed = Number(payload.removed ?? 0);
        const still = Number(payload.running ?? 0);
        const label = scope === 'completed' ? '已完成记录' : '记录';
        setStatus(`已清除 ${removed} 条${label}${still ? `，${still} 项仍在下载未清除` : ''}；本地文件不受影响。`);
      } else {
        setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '清除失败'}`);
      }
      await load();
    } finally {
      setBusy(false);
    }
  };

  const failed = records.filter((record) => record.status === 'failed').length;
  const completed = records.filter((record) => record.status === 'done' || record.status === 'reused').length;
  const totalRate = records.reduce(
    (sum, record) => (LIVE_STATUSES.has(record.status) ? sum + (Number(record.bytes_per_second) || 0) : sum),
    0,
  );

  const retry = async () => {
    setBusy(true);
    try {
      const payload = await retryDownloads();
      if (payload.ok) {
        setStatus(`已重新入队 ${Number(payload.retried ?? 0)} 项，临时文件已清除。`);
      } else {
        setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '重试失败'}`);
      }
      await load();
    } catch (error) {
      setStatus(`重试请求失败：${String(error)}`);
    } finally {
      setBusy(false);
    }
  };

  // 定时重试：按输入秒数反复调用与「重新下载失败项」同一个 retry()，不限次数，点停止才停
  const retryRef = useRef(retry);
  useEffect(() => {
    retryRef.current = retry;
  });

  useEffect(() => {
    if (!autoRetry) return undefined;
    const seconds = Number(intervalText);
    const timer = setInterval(() => void retryRef.current(), seconds * 1000);
    return () => clearInterval(timer);
  }, [autoRetry, intervalText]);

  const toggleAutoRetry = () => {
    if (autoRetry) {
      setAutoRetry(false);
      setStatus('已停止定时重试。');
      return;
    }
    const seconds = Number(intervalText.trim());
    if (!/^\d+(\.\d+)?$/.test(intervalText.trim()) || seconds <= 0) {
      setStatus('间隔秒数要填大于 0 的数字，定时重试没有开启。');
      return;
    }
    setAutoRetry(true);
    setStatus(`已开始定时重试：每 ${seconds} 秒重试一次失败项，点「停止定时重试」结束。`);
    void retry();
  };

  const stopAll = async () => {
    setBusy(true);
    try {
      const payload = await stopDownloads();
      if (payload.ok) {
        setStatus(`已停止 ${Number(payload.stopped ?? 0)} 项下载，未保留进度。`);
      } else {
        setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '停止失败'}`);
      }
      await load();
    } catch (error) {
      setStatus(`停止请求失败：${String(error)}`);
    } finally {
      setBusy(false);
    }
  };

  const fixNames = async () => {
    setBusy(true);
    try {
      const payload = await fixDownloadNames();
      if (payload.ok) {
        const count = (key: string) => Number(payload[key] ?? 0);
        setStatus(
          `文件名修复：重命名 ${count('renamed')}，已正确 ${count('already')}，失败 ${count('failed')}，` +
            `Unknown 占位 ${count('unknown')}，跳过 ${count('skipped')}（无路径、文件已不在或下载历史没拉到）`
        );
      } else {
        setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '修复失败'}`);
      }
      await load();
    } catch (error) {
      setStatus(`修复请求失败：${String(error)}`);
    } finally {
      setBusy(false);
    }
  };

  const actOn = async (record: DownloadRecord) => {
    const live = LIVE_STATUSES.has(record.status);
    setBusy(true);
    try {
      const payload = live ? await stopDownloads(record.id) : await retryDownloads(record.id);
      if (payload.ok) {
        setStatus(live ? `已停止编号 ${record.id}，未保留进度。` : `已重新入队编号 ${record.id}。`);
      } else {
        setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? (live ? '停止失败' : '重试失败')}`);
      }
      await load();
    } catch (error) {
      setStatus(`请求失败：${String(error)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="glass-panel" style={{ padding: '1.4rem' }}>
      <div className="dl-toolbar">
        <h2 style={{ fontSize: '1.1rem' }}>下载列表</h2>
        <span className="auto-retry">
          <input
            className="range-input"
            type="text"
            inputMode="numeric"
            value={intervalText}
            disabled={autoRetry}
            onChange={(event) => setIntervalText(event.target.value)}
            title="重试间隔，单位秒"
          />
          <span>秒</span>
          <button type="button" onClick={toggleAutoRetry} disabled={autoRetry ? false : busy}>
            {autoRetry ? '停止定时重试' : '定时重试'}
          </button>
        </span>
        <div className="buttons">
          <span
            style={{ fontSize: '0.82rem', color: 'var(--text-secondary)', whiteSpace: 'nowrap', alignSelf: 'center' }}
            title="队列中所有在下载任务的实时速度之和"
          >
            总速度 {running ? `${formatBytes(totalRate)}/s` : '—'}
          </span>
          <button type="button" onClick={() => void load()} disabled={busy}>
            刷新
          </button>
          <button type="button" onClick={() => void stopAll()} disabled={busy || running === 0}>
            {running ? `停止下载（${running}）` : '停止下载'}
          </button>
          <button type="button" onClick={() => void retry()} disabled={busy || failed === 0}>
            {failed ? `重新下载失败项（${failed}）` : '重新下载失败项'}
          </button>
          {SHOW_FIX_NAMES ? (
            <button type="button" onClick={() => void fixNames()} disabled={busy}>
              修复文件名
            </button>
          ) : null}
          <button type="button" onClick={() => void clear()} disabled={busy || records.length === 0}>
            清除下载记录
          </button>
          <button type="button" onClick={() => void clear('completed')} disabled={busy || completed === 0}>
            {completed ? `清除已完成记录（${completed}）` : '清除已完成记录'}
          </button>
        </div>
      </div>

      <div style={{ fontSize: '0.76rem', color: 'var(--text-secondary)', marginBottom: '0.7rem' }}>
        并发上限 {limit} · 下载中 {running} · {records.length} 条记录
        {directory ? ` · 目录 ${directory}` : ''}
      </div>

      {!logged ? <div className="notice">尚未登录，这里显示的是本机已有的下载记录。</div> : null}
      {status ? <div className="notice">{status}</div> : null}

      {records.length ? (
        <table className="dl-table">
          <thead>
            <tr>
              <th>编号</th>
              <th>状态</th>
              <th>文件名</th>
              <th>完整路径</th>
              <th>进度</th>
              <th>速度</th>
              <th>时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {records.map((record) => (
              <tr key={record.id} className={record.status === 'failed' ? 'bad' : ''}>
                <td>{record.id}</td>
                <td>{STATUS_LABELS[record.status] ?? record.status}</td>
                <td>
                  {record.name || '(未命名)'}
                  {record.error ? <div className="err">{record.error}</div> : null}
                </td>
                <td className="path" title={record.path}>
                  {record.path || '—'}
                </td>
                <td>
                  <div className="meter">
                    <i style={{ width: `${progressPercent(record)}%` }} />
                  </div>
                  <span style={{ fontSize: '0.72rem', color: 'var(--text-secondary)' }}>
                    {progressPercent(record)}% · {formatBytes(record.bytes_done)}
                    {record.bytes_total ? ` / ${formatBytes(record.bytes_total)}` : ''}
                  </span>
                </td>
                <td style={{ whiteSpace: 'nowrap' }}>{formatSpeed(record)}</td>
                <td title={record.finished_at ? `完成于 ${formatStamp(record.finished_at)}` : undefined}>
                  {formatStamp(record.created_at)}
                </td>
                <td style={{ whiteSpace: 'nowrap' }}>
                  {LIVE_STATUSES.has(record.status) || record.status === 'failed' ? (
                    <button
                      type="button"
                      style={{ padding: '0.2rem 0.5rem', fontSize: '0.72rem' }}
                      disabled={busy}
                      onClick={() => void actOn(record)}
                    >
                      {LIVE_STATUSES.has(record.status) ? '停止下载' : '重试'}
                    </button>
                  ) : (
                    <span style={{ color: 'var(--text-secondary)' }}>—</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="empty">还没有下载记录。在首页、书单详情或下载历史里勾选书籍点「下载选中」即可入队。</div>
      )}
    </section>
  );
}
