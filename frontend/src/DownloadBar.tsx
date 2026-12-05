import { useState } from 'react';
import type { ReactNode } from 'react';
import { zlibRequest } from './api';
import type { ZlibDomain } from './api';

export const BATCH_LIMIT = 50;

export interface DownloadEntry {
  key: string;
  link: string;
  name: string;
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
  const [downloading, setDownloading] = useState(false);
  const keys = entries.map((entry) => entry.key);
  const allChecked = keys.length > 0 && keys.every((key) => selected.has(key));
  const chosen = entries.filter((entry) => selected.has(entry.key));
  const overLimit = chosen.length > BATCH_LIMIT;

  const download = async () => {
    const items = chosen
      .filter((entry) => entry.link)
      .map((entry) => ({ link: entry.link, filename_hint: entry.name.slice(0, 60) }));

    if (!items.length) {
      onResult('选中的条目里没有可用的下载入口。');
      return;
    }

    setDownloading(true);
    try {
      const payload = await zlibRequest('/api/zlib/download/batch', { domain }, {
        method: 'POST',
        body: JSON.stringify({ items, domain }),
      });
      if (payload.ok) {
        const saved = (payload.saved as unknown[]) ?? [];
        const skipped = (payload.skipped as unknown[]) ?? [];
        const failed = (payload.failed as unknown[]) ?? [];
        onResult(`下载完成：新增 ${saved.length}，已存在 ${skipped.length}，失败 ${failed.length}`);
      } else {
        onResult(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '下载失败'}`);
      }
    } catch (error) {
      onResult(`下载请求失败：${String(error)}`);
    } finally {
      setDownloading(false);
    }
  };

  const working = busy || downloading;

  return (
    <div className="toolbar">
      <label style={{ display: 'flex', gap: '0.4rem', alignItems: 'center', fontSize: '0.8rem' }}>
        <input
          type="checkbox"
          checked={allChecked}
          disabled={!keys.length || working}
          onChange={(event) => onToggleAll(keys, event.target.checked)}
        />
        全选（{keys.length} 条可见）
      </label>
      <button type="button" onClick={() => onInvert(keys)} disabled={!keys.length || working}>
        反选
      </button>
      <button type="button" onClick={() => void download()} disabled={working || !chosen.length || overLimit}>
        {downloading ? '下载中…' : `下载选中（${chosen.length}）`}
      </button>
      {overLimit ? (
        <span style={{ fontSize: '0.74rem', color: 'var(--danger-color)' }}>
          单次最多 {BATCH_LIMIT} 本，请减少选择
        </span>
      ) : null}
      {note}
    </div>
  );
}
