import { useEffect, useMemo, useState } from 'react';
import DownloadBar from './DownloadBar';
import { useSelection } from './useSelection';
import { authorNames, queueDownloads, zlibRequest } from './api';
import { useLocalDownloads } from './useLocalDownloads';
import type { Book, ZlibDomain } from './api';

interface Props {
  domain: ZlibDomain;
  logged: boolean;
  onOpenBook: (url: string) => void;
}

function toLocalStamp(rawDate?: string, rawTime?: string): string {
  // History rows read "05.12.2026" plus "13:34"; render as 2026-12-05 13:34.
  const parts = String(rawDate ?? '').split('.');
  if (parts.length !== 3) return `${rawDate ?? ''} ${rawTime ?? ''}`.trim();
  const [day, month, year] = parts;
  return `${year}-${month}-${day}${rawTime ? ` ${rawTime}` : ''}`;
}

const PAGE_SIZE = 50;

export default function HistoryPage({ domain, logged, onOpenBook }: Props) {
  const [rows, setRows] = useState<Book[]>([]);
  const [titleFilter, setTitleFilter] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(0);
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [exhausted, setExhausted] = useState(false);
  const [rangeFrom, setRangeFrom] = useState('');
  const [rangeTo, setRangeTo] = useState('');
  const [loadedDomain, setLoadedDomain] = useState<string | null>(null);
  const { selected, toggle, applyTo, invert } = useSelection();
  const local = useLocalDownloads();

  const keyOf = (row: Book, index: number) => String(row.download_url ?? row.url ?? `row-${index}`);

  const refresh = async () => {
    setBusy(true);
    setStatus(null);
    try {
      const history = await zlibRequest('/api/zlib/history', { page: 1, date_from: dateFrom, date_to: dateTo, domain });
      if (!history.ok) {
        setStatus(`${history.error?.code ?? 'unknown'}：${history.error?.message ?? '读取失败'}`);
        setRows([]);
      } else {
        // 刷新只取第一页，之前追加的页收回，需要时再点加载下一页
        setRows(history.items ?? []);
        setLoadedDomain(domain);
        setPage(1);
        setExhausted((history.items ?? []).length < PAGE_SIZE);
        if (!(history.items ?? []).length) setStatus('该条件下没有下载记录。');
      }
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
  }, [logged]);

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

  const entries = useMemo(
    () =>
      visible.map((row, index) => ({
        key: keyOf(row, index),
        link: String(row.download_url ?? ''),
        name: String(row.name ?? ''),
        authors: authorNames(row),
        ref: String(row.url ?? ''),
        id: row.id ?? '',
      })),
    [visible]
  );

  const downloadOne = async (row: Book) => {
    const payload = await queueDownloads(
      [
        {
          link: String(row.download_url ?? ''),
          filename_hint: String(row.name ?? ''),
          authors: authorNames(row),
          book_ref: String(row.url ?? ''),
          book_id: row.id ?? '',
          title: String(row.name ?? ''),
        },
      ],
      domain
    );
    setStatus(
      payload.ok
        ? `已加入下载队列，编号 ${((payload.ids as number[]) ?? []).join('、')}`
        : `${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '入队失败'}`
    );
  };

  const wallKeys = entries.map((entry) => entry.key).join('|');

  useEffect(() => {
    if (!wallKeys) return undefined;
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) {
        void local.mark(entries.map((entry) => ({ key: entry.key, id: entry.id, ref: entry.ref })));
      }
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wallKeys]);

  const localSelected = useMemo(
    () => Array.from(selected).filter((key) => local.keys.has(key)),
    [selected, local.keys]
  );

  const dropLocal = () => {
    applyTo(localSelected, false);
    setStatus(`已取消 ${localSelected.length} 项已本地下载书籍的勾选。`);
  };

  // 按屏幕上的序号（第 1 条起）选中一个闭区间，含两端；区间外的勾选同时清掉。
  // 值非法（空、非数字、起点<1、起点>终点）或整个区间还没加载出来时，一律不动现有勾选。
  const pickRange = (fromText: string, toText: string) => {
    const from = fromText.trim();
    const to = toText.trim();
    if (!/^\d+$/.test(from) || !/^\d+$/.test(to)) return;
    const start = Number(from);
    const end = Number(to);
    if (start < 1 || end < start) return;

    const picked = entries.slice(start - 1, end).map((entry) => entry.key).filter(Boolean);
    if (!picked.length) return;
    const inside = new Set(picked);
    applyTo(
      entries.filter((entry) => entry.key && !inside.has(entry.key)).map((entry) => entry.key),
      false
    );
    applyTo(picked, true);
    setStatus(`已勾选第 ${start}–${end} 条（命中 ${picked.length} 条，本批已加载 ${rows.length} 条）。`);
  };

  const stale = loadedDomain !== null && loadedDomain !== domain;

  return (
    <section className="glass-panel" style={{ padding: '1.4rem' }}>
      <div className="page-head">
        <h2>下载历史</h2>
        <span style={{ fontSize: '0.76rem', color: 'var(--text-secondary)' }}>
          当日下载配额显示在顶栏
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
          {busy ? '读取中…' : '刷新（只取第一页）'}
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
        <button type="button" onClick={dropLocal} disabled={!localSelected.length}>
          {localSelected.length ? `不勾选已本地下载（${localSelected.length}）` : '不勾选已本地下载'}
        </button>
      </div>

      <DownloadBar
        domain={domain}
        entries={entries}
        selected={selected}
        onToggleAll={applyTo}
        onInvert={invert}
        busy={busy}
        onResult={(message) => setStatus(message)}
        note={
          <span className="loaded-note">
            已加载 {rows.length} 条{exhausted ? '，已到末尾' : ''}
            <span className="range-pick">
              按序号选中
              <input
                className="range-input"
                type="text"
                inputMode="numeric"
                placeholder="起点"
                value={rangeFrom}
                onChange={(event) => {
                  setRangeFrom(event.target.value);
                  pickRange(event.target.value, rangeTo);
                }}
              />
              <span className="dash">–</span>
              <input
                className="range-input"
                type="text"
                inputMode="numeric"
                placeholder="终点"
                value={rangeTo}
                onChange={(event) => {
                  setRangeTo(event.target.value);
                  pickRange(rangeFrom, event.target.value);
                }}
              />
              条
            </span>
          </span>
        }
      />

      {!logged ? <div className="notice">请先在顶栏登录。</div> : null}
      {stale ? <div className="notice">站点已切换为 {domain}，下方仍是 {loadedDomain} 的记录，点「刷新」重新获取。</div> : null}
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
                  onChange={(event) => toggle(key, event.target.checked)}
                />
                <span className="idx">{index + 1}</span>
                <span className="when">{toLocalStamp(row.date, row.time)}</span>
                <span className="label" title={String(row.name ?? '')} onClick={() => row.url && onOpenBook(String(row.url))}>
                  {String(row.name ?? '(无标题)')}
                </span>
                {local.keys.has(key) ? <span className="row-local">已本地下载</span> : null}
                <button
                  type="button"
                  style={{ padding: '0.25rem 0.6rem', fontSize: '0.74rem' }}
                  disabled={busy || !row.download_url}
                  onClick={() => void downloadOne(row)}
                >
                  下载
                </button>
              </div>
            );
          })}
          {!exhausted ? (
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
