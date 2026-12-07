import { useState } from 'react';
import type { ReactNode } from 'react';
import { queueDownloads } from './api';
import type { ZlibDomain } from './api';

export interface DownloadEntry {
  key: string;
  link: string;
  name: string;
  authors?: string[];
  ref?: string;
  id?: string | number;
}

interface DownloadBarProps {
  domain: ZlibDomain;
  entries: DownloadEntry[];
  selected: Set<string>;
  onToggleAll: (keys: string[], next: boolean) => void;
  onInvert: (keys: string[]) => void;
  onResult: (message: string) => void;
  busy?: boolean;
  note?: ReactNode;
}

export default function DownloadBar({
  domain,
  entries,
  selected,
  onToggleAll,
  onInvert,
  onResult,
  busy = false,
  note,
}: DownloadBarProps) {
  const [working, setWorking] = useState(false);
  const keys = entries.map((entry) => entry.key);
  const allChecked = keys.length > 0 && keys.every((key) => selected.has(key));
  const chosen = entries.filter((entry) => selected.has(entry.key));

  const enqueue = async () => {
    const items = chosen
      .filter((entry) => entry.link)
      .map((entry) => ({
        link: entry.link,
        filename_hint: entry.name,
        authors: entry.authors ?? [],
        book_ref: entry.ref ?? '',
        book_id: entry.id ?? '',
        title: entry.name,
      }));

    if (!items.length) {
      onResult('选中的条目里没有可用的下载入口。');
      return;
    }

    setWorking(true);
    try {
      const payload = await queueDownloads(items, domain);
      if (payload.ok) {
        const queued = Number(payload.queued ?? items.length);
        const skipped = chosen.length - items.length;
        onResult(
          `已加入下载队列 ${queued} 项，可在左侧「下载列表」查看进度${skipped ? `；${skipped} 项没有下载入口被跳过` : ''}`
        );
      } else {
        onResult(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '入队失败'}`);
      }
    } catch (error) {
      onResult(`入队请求失败：${String(error)}`);
    } finally {
      setWorking(false);
    }
  };

  const disabled = busy || working;

  return (
    <div className="toolbar">
      <label style={{ display: 'flex', gap: '0.4rem', alignItems: 'center', fontSize: '0.8rem' }}>
        <input
          type="checkbox"
          checked={allChecked}
          disabled={!keys.length || disabled}
          onChange={(event) => onToggleAll(keys, event.target.checked)}
        />
        全选（{keys.length} 条可见）
      </label>
      <button type="button" onClick={() => onInvert(keys)} disabled={!keys.length || disabled}>
        反选
      </button>
      <button type="button" onClick={() => void enqueue()} disabled={disabled || !chosen.length}>
        {working ? '入队中…' : `下载选中（${chosen.length}）`}
      </button>
      {note}
    </div>
  );
}
