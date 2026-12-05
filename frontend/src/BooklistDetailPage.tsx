import { useEffect, useMemo, useState } from 'react';
import CoverTile from './CoverTile';
import DownloadBar from './DownloadBar';
import { useDownloadedTokens } from './useDownloadedTokens';
import { useSelection } from './useSelection';
import { bookKey, zlibRequest } from './api';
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
  const { tokens, reload } = useDownloadedTokens(domain, logged);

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
          },
        };
      }),
    [books]
  );

  useEffect(() => {
    if (!logged || !listUrl) return undefined;
    let cancelled = false;
    void (async () => {
      setBusy(true);
      try {
        const payload = await zlibRequest('/api/zlib/booklists/books', { list_url: listUrl, page, domain });
        if (cancelled) return;
        if (payload.ok) {
          setBooks(payload.items ?? []);
          clear();
          setStatus(payload.items?.length ? null : '该书单暂时没有可显示的内容。');
        } else {
          setBooks([]);
          clear();
          setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '读取失败'}`);
        }
      } finally {
        if (!cancelled) setBusy(false);
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listUrl, page, domain, logged]);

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
        </div>
      </div>

      {!logged ? <div className="notice">请先在顶栏登录。</div> : null}
      {logged && !listUrl ? <div className="notice">缺少书单链接。</div> : null}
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
            onResult={(message) => {
              setStatus(message);
              if (message.startsWith('下载完成')) void reload();
            }}
          />
          <div className="book-wall">
            {tiles.map(({ book, entry }) => (
              <CoverTile
                key={entry.key}
                book={book}
                selected={selected.has(entry.key)}
                onToggle={(next) => toggle(entry.key, next)}
                downloaded={tokens.has(entry.key)}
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
