import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import CoverTile from './CoverTile';
import DownloadBar from './DownloadBar';
import { useDownloadedTokens } from './useDownloadedTokens';
import { useLocalDownloads } from './useLocalDownloads';
import { useSelection } from './useSelection';
import { authorNames, bookKey, zlibRequest } from './api';
import type { Book, ZlibDomain } from './api';

interface Props {
  listUrl: string;
  domain: ZlibDomain;
  logged: boolean;
  onOpenBook: (url: string) => void;
  onAuthor: (name: string) => void;
}

export default function BooklistDetailPage({ listUrl, domain, logged, onOpenBook, onAuthor }: Props) {
  const [books, setBooks] = useState<Book[]>([]);
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { selected, toggle, applyTo, invert, clear } = useSelection();
  const { tokens } = useDownloadedTokens(domain, logged);
  const local = useLocalDownloads();

  const tiles = useMemo(
    () =>
      books.map((book, index) => {
        const key = bookKey(book) || `${book.url ?? 'row'}-${index}`;
        return {
          book,
          entry: {
            key,
            link: String(book.download_url ?? ''),
            name: String(book.name ?? book.title ?? ''),
            authors: authorNames(book),
            ref: String(book.url ?? ''),
          },
        };
      }),
    [books]
  );

  const [loadedDomain, setLoadedDomain] = useState<string | null>(null);
  const startedFor = useRef<string | null>(null);

  const load = useCallback(async () => {
    setBusy(true);
    try {
      const payload = await zlibRequest('/api/zlib/booklists/books', { list_url: listUrl, page, domain });
      if (payload.ok) {
        setBooks(payload.items ?? []);
        setLoadedDomain(domain);
        clear();
        setStatus(payload.items?.length ? null : '该书单暂时没有可显示的内容。');
      } else {
        setBooks([]);
        clear();
        setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '读取失败'}`);
      }
    } finally {
      setBusy(false);
    }
  }, [listUrl, page, domain, clear]);

  useEffect(() => {
    if (!logged || !listUrl) return undefined;
    // 翻页是按钮驱动的，允许重新获取；换站点不算触发条件
    const marker = `${listUrl}|${page}`;
    if (startedFor.current === marker) return undefined;
    startedFor.current = marker;
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) void load();
    });
    return () => {
      alive = false;
    };
  }, [logged, listUrl, page, load]);

  const stale = loadedDomain !== null && loadedDomain !== domain;

  return (
    <section className="glass-panel" style={{ padding: '1.4rem' }}>
      <div className="page-head">
        <h2>书单详情</h2>
        <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
          <button type="button" onClick={() => setPage((value) => Math.max(1, value - 1))} disabled={page <= 1 || busy}>
            上一页
          </button>
          <span style={{ fontSize: '0.78rem', color: 'var(--text-secondary)' }}>第 {page} 页</span>
          <button type="button" onClick={() => setPage((value) => value + 1)} disabled={busy || books.length === 0}>
            下一页
          </button>
          <button type="button" onClick={() => void load()} disabled={busy || !listUrl}>
            刷新
          </button>
        </div>
      </div>

      {!logged ? <div className="notice">请先在顶栏登录。</div> : null}
      {logged && !listUrl ? <div className="notice">缺少书单链接。</div> : null}
      {stale ? <div className="notice">站点已切换为 {domain}，本页仍是 {loadedDomain} 的结果，点「刷新」重新获取。</div> : null}
      {status ? <div className="notice">{status}</div> : null}
      {busy && !books.length ? <div className="notice">读取中…</div> : null}

      {books.length ? (
        <>
          <DownloadBar
            domain={domain}
            entries={tiles.map((tile) => tile.entry)}
            selected={selected}
            onToggleAll={applyTo}
            onInvert={invert}
            busy={busy}
            onResult={(message) => setStatus(message)}
          />
          <div className="book-wall">
            {tiles.map(({ book, entry }) => (
              <CoverTile
                key={entry.key}
                book={book}
                selected={selected.has(entry.key)}
                onToggle={(next) => toggle(entry.key, next)}
                downloaded={tokens.has(entry.key)}
                local={local.tokens.has(entry.key)}
                onOpen={() => book.url && onOpenBook(String(book.url))}
                onAuthor={onAuthor}
              />
            ))}
          </div>
        </>
      ) : null}
    </section>
  );
}
