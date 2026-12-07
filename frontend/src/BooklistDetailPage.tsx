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
  const [pages, setPages] = useState(0);
  const [exhausted, setExhausted] = useState(false);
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
            id: book.id ?? '',
          },
        };
      }),
    [books]
  );

  const [loadedDomain, setLoadedDomain] = useState<string | null>(null);
  const startedFor = useRef<string | null>(null);

  const load = useCallback(
    async (target: number, append: boolean) => {
      setBusy(true);
      try {
        const payload = await zlibRequest('/api/zlib/booklists/books', { list_url: listUrl, page: target, domain });
        if (payload.ok) {
          const items = (payload.items ?? []) as Book[];
          setBooks((prev) => (append ? prev.concat(items) : items));
          setLoadedDomain(domain);
          if (!append) clear();
          setPage(target);
          const total = Number(payload.total ?? 0) || 0;
          setPages(total);
          setExhausted(total > 0 ? target >= total : items.length === 0);
          setStatus(
            items.length
              ? append
                ? `已追加 ${items.length} 条。`
                : null
              : append
                ? '已经没有下一页了。'
                : '该书单暂时没有可显示的内容。'
          );
        } else {
          if (!append) {
            setBooks([]);
            clear();
          }
          setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '读取失败'}`);
        }
      } finally {
        setBusy(false);
      }
    },
    [listUrl, domain, clear]
  );

  useEffect(() => {
    if (!logged || !listUrl) return undefined;
    // 只在换了书单或换站点后自动取第一页，追加靠「加载下一页」按钮
    const marker = `${listUrl}|${domain}`;
    if (startedFor.current === marker) return undefined;
    startedFor.current = marker;
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) void load(1, false);
    });
    return () => {
      alive = false;
    };
  }, [logged, listUrl, domain, load]);

  const localSelected = useMemo(
    () => Array.from(selected).filter((key) => local.keys.has(key)),
    [selected, local.keys]
  );

  const dropLocal = () => {
    applyTo(localSelected, false);
    setStatus(`已取消 ${localSelected.length} 项已本地下载书籍的勾选。`);
  };

  const wallKeys = tiles.map((tile) => tile.entry.key).join('|');

  useEffect(() => {
    if (!wallKeys) return undefined;
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) {
        void local.mark(tiles.map(({ entry }) => ({ key: entry.key, title: entry.name, authors: entry.authors })));
      }
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wallKeys]);

  const stale = loadedDomain !== null && loadedDomain !== domain;

  return (
    <section className="glass-panel" style={{ padding: '1.4rem' }}>
      <div className="page-head">
        <h2>书单详情</h2>
        <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
          <span style={{ fontSize: '0.78rem', color: 'var(--text-secondary)' }}>
            已加载 {books.length} 本{pages ? ` / 共 ${pages} 页` : ''}
          </span>
          <button type="button" onClick={() => void load(1, false)} disabled={busy || !listUrl}>
            {busy ? '读取中…' : '刷新（只取第一页）'}
          </button>
          <button type="button" onClick={dropLocal} disabled={!localSelected.length}>
            {localSelected.length ? `不勾选已本地下载（${localSelected.length}）` : '不勾选已本地下载'}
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
                local={local.keys.has(entry.key)}
                onOpen={() => book.url && onOpenBook(String(book.url))}
                onAuthor={onAuthor}
              />
            ))}
          </div>
          {!exhausted ? (
            <div style={{ textAlign: 'center', padding: '1rem' }}>
              <button type="button" onClick={() => void load(page + 1, true)} disabled={busy}>
                {busy ? '加载中…' : `加载下一页（第 ${page + 1} 页）`}
              </button>
            </div>
          ) : (
            <div style={{ textAlign: 'center', padding: '0.8rem', fontSize: '0.76rem', color: 'var(--text-secondary)' }}>
              已加载全部 {books.length} 本
            </div>
          )}
        </>
      ) : null}
    </section>
  );
}
