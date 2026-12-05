import { useEffect, useMemo, useRef, useState } from 'react';
import { zlibRequest } from './api';
import type { Book, ZlibDomain } from './api';

interface Props {
  domain: ZlibDomain;
  logged: boolean;
  onOpenBook: (url: string) => void;
}

interface Limits {
  daily_amount?: number;
  daily_allowed?: number;
  daily_remaining?: number;
  source?: string;
}

function toLocalStamp(rawDate?: string, rawTime?: string): string {
  // History rows read "05.12.2026" plus "13:34"; render as 2026-12-05 13:34.
  const parts = String(rawDate ?? '').split('.');
  if (parts.length !== 3) return `${rawDate ?? ''} ${rawTime ?? ''}`.trim();
  const [day, month, year] = parts;
  return `${year}-${month}-${day}${rawTime ? ` ${rawTime}` : ''}`;
}

export default function HistoryPage({ domain, logged, onOpenBook }: Props) {
  const [rows, setRows] = useState<Book[]>([]);
  const [limits, setLimits] = useState<Limits | null>(null);
  const [titleFilter, setTitleFilter] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [page, setPage] = useState(0);
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [exhausted, setExhausted] = useState(false);
  const [showLoader, setShowLoader] = useState(false);
  const sentinel = useRef<HTMLDivElement | null>(null);
  const PAGE_SIZE = 50;

  const refresh = async () => {
    setBusy(true);
    setStatus(null);
    try {
      const [history, quota] = await Promise.all([
        zlibRequest('/api/zlib/history', { page: 1, date_from: dateFrom, date_to: dateTo, domain }),
        zlibRequest('/api/zlib/limits', { domain }),
      ]);
      if (!history.ok) {
        setStatus(`${history.error?.code ?? 'unknown'}：${history.error?.message ?? '读取失败'}`);
        setRows([]);
      } else {
        setRows(history.items ?? []);
        setPage(1);
        setExhausted((history.items ?? []).length < PAGE_SIZE);
        if (!(history.items ?? []).length) setStatus('该条件下没有下载记录。');
      }
      if (quota.ok) setLimits((quota.limits as Limits) ?? null);
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!logged) return undefined;
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) void refresh();
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [logged, domain]);

  const loadMore = async () => {
    if (busy || exhausted || page === 0) return;
    setBusy(true);
    try {
      const payload = await zlibRequest('/api/zlib/history', {
        page: page + 1,
        date_from: dateFrom,
        date_to: dateTo,
        domain,
      });
      if (!payload.ok) {
        setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '加载失败'}`);
        setExhausted(true);
      } else {
        const fresh = payload.items ?? [];
        setRows((prev) => [...prev, ...fresh]);
        setPage(page + 1);
        setExhausted(fresh.length < PAGE_SIZE);
        if (!fresh.length) setStatus('已到达末尾。');
        // 新加载的行默认不选中，因此不改动 selected
      }
    } finally {
      setBusy(false);
    }
  };

  const visible = useMemo(() => {
    const needle = titleFilter.trim().toLowerCase();
    if (!needle) return rows;
    return rows.filter((row) => String(row.name ?? '').toLowerCase().includes(needle));
  }, [rows, titleFilter]);

  const keyOf = (row: Book, index: number) => String(row.download_url ?? row.url ?? `row-${index}`);

  const allChecked = visible.length > 0 && visible.every((row, index) => selected.has(keyOf(row, index)));

  const toggleAll = (next: boolean) => {
    const clone = new Set(selected);
    visible.forEach((row, index) => {
      const key = keyOf(row, index);
      if (next) clone.add(key);
      else clone.delete(key);
    });
    setSelected(clone);
  };

  const invert = () => {
    const clone = new Set(selected);
    visible.forEach((row, index) => {
      const key = keyOf(row, index);
      if (clone.has(key)) clone.delete(key);
      else clone.add(key);
    });
    setSelected(clone);
  };

  const download = async (items: Array<Record<string, string>>) => {
    if (!items.length) {
      setStatus('没有选中任何书籍。');
      return;
    }
    setBusy(true);
    setStatus(null);
    try {
      const payload = await zlibRequest('/api/zlib/download/batch', { domain }, {
        method: 'POST',
        body: JSON.stringify({ items, domain }),
      });
      if (payload.ok) {
        const saved = (payload.saved as unknown[]) ?? [];
        const skipped = (payload.skipped as unknown[]) ?? [];
        const failed = (payload.failed as unknown[]) ?? [];
        setStatus(`下载完成：新增 ${saved.length}，已存在 ${skipped.length}，失败 ${failed.length}`);
      } else {
        setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '下载失败'}`);
      }
    } finally {
      setBusy(false);
    }
  };

  const selectedItems = () =>
    visible
      .map((row, index) => ({ row, key: keyOf(row, index) }))
      .filter(({ key }) => selected.has(key))
      .map(({ row }) => ({
        link: String(row.download_url ?? ''),
        filename_hint: String(row.name ?? '').slice(0, 60),
      }))
      .filter((entry) => entry.link);

  useEffect(() => {
    const node = sentinel.current;
    if (!node) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) setShowLoader(true);
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const percent = limits && limits.daily_allowed
    ? Math.min(100, Math.round(((limits.daily_amount ?? 0) / limits.daily_allowed) * 100))
    : 0;

  return (
    <section className="glass-panel" style={{ padding: '1.4rem' }}>
      <div className="page-head">
        <h2>下载历史</h2>
        <span style={{ fontSize: '0.76rem', color: 'var(--text-secondary)' }}>
          {limits?.source === 'eapi' ? '配额来源 eAPI' : '配额来源 HTML'}
        </span>
      </div>

      <div className="quota">
        <div className="bar">
          <i style={{ width: `${percent}%` }} />
        </div>
        <span className="num">
          {limits ? `${limits.daily_amount ?? 0}/${limits.daily_allowed ?? 0}` : '—/—'}
        </span>
      </div>

      <div className="filters">
        <label className="field" style={{ minWidth: 200 }}>
          <span>标题筛选（仅本页已加载）</span>
          <input type="text" value={titleFilter} onChange={(event) => setTitleFilter(event.target.value)} />
        </label>
        <label className="field" style={{ minWidth: 150 }}>
          <span>起始日期</span>
          <input type="date" value={dateFrom} onChange={(event) => setDateFrom(event.target.value)} />
        </label>
        <label className="field" style={{ minWidth: 150 }}>
          <span>结束日期</span>
          <input type="date" value={dateTo} onChange={(event) => setDateTo(event.target.value)} />
        </label>
        <button type="button" onClick={() => void refresh()} disabled={busy || !logged}>
          {busy ? '读取中…' : '应用时间筛选'}
        </button>
        <button
          type="button"
          onClick={() => {
            setDateFrom('');
            setDateTo('');
          }}
          disabled={busy}
        >
          清空日期
        </button>
      </div>

      <div className="toolbar">
        <label style={{ display: 'flex', gap: '0.4rem', alignItems: 'center', fontSize: '0.8rem' }}>
          <input type="checkbox" checked={allChecked} onChange={(event) => toggleAll(event.target.checked)} />
          全选（{visible.length} 条可见）
        </label>
        <button type="button" onClick={invert} disabled={!visible.length}>
          反选
        </button>
        <button type="button" onClick={() => void download(selectedItems())} disabled={busy || selected.size === 0}>
          下载选中（{selected.size}）
        </button>
        <span style={{ fontSize: '0.74rem', color: 'var(--text-secondary)' }}>
          已加载 {rows.length} 条{exhausted ? '，已到末尾' : ''}
        </span>
      </div>

      {!logged ? <div className="notice">请先在顶栏登录。</div> : null}
      {logged && status ? <div className="notice">{status}</div> : null}

      {visible.length ? (
        <div>
          {visible.map((row, index) => {
            const key = keyOf(row, index);
            return (
              <div className="row" key={key}>
                <input
                  type="checkbox"
                  checked={selected.has(key)}
                  onChange={(event) => {
                    const clone = new Set(selected);
                    if (event.target.checked) clone.add(key);
                    else clone.delete(key);
                    setSelected(clone);
                  }}
                />
                <span className="idx">{index + 1}</span>
                <span className="when">{toLocalStamp(row.date, row.time)}</span>
                <span className="label" title={String(row.name ?? '')} onClick={() => row.url && onOpenBook(String(row.url))}>
                  {String(row.name ?? '(无标题)')}
                </span>
                <button
                  type="button"
                  style={{ padding: '0.25rem 0.6rem', fontSize: '0.74rem' }}
                  disabled={busy || !row.download_url}
                  onClick={() =>
                    void download([
                      {
                        link: String(row.download_url ?? ''),
                        filename_hint: String(row.name ?? '').slice(0, 60),
                      },
                    ])
                  }
                >
                  下载
                </button>
              </div>
            );
          })}
          <div ref={sentinel} />
          {!exhausted && showLoader ? (
            <div style={{ textAlign: 'center', padding: '1rem' }}>
              <button type="button" onClick={() => void loadMore()} disabled={busy}>
                {busy ? '加载中…' : `加载下一页（第 ${page + 1} 页）`}
              </button>
            </div>
          ) : null}
        </div>
      ) : (
        !busy && <div className="empty">没有可显示的下载记录。</div>
      )}
    </section>
  );
}
