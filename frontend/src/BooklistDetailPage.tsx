import { useEffect, useState } from 'react';
import CoverTile from './CoverTile';
import { zlibRequest } from './api';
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
          setStatus(payload.items?.length ? null : '该书单暂时没有可显示的内容。');
        } else {
          setBooks([]);
          setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '读取失败'}`);
        }
      } finally {
        if (!cancelled) setBusy(false);
      }
    })();
    return () => {
      cancelled = true;
    };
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
        <div className="book-wall">
          {books.map((book, index) => (
            <CoverTile
              key={`${book.url ?? book.id ?? 'row'}-${index}`}
              book={book}
              downloaded={Boolean(book.download_url)}
              onOpen={() => book.url && onOpenBook(String(book.url))}
              onAuthor={onAuthor}
            />
          ))}
        </div>
      ) : null}
    </section>
  );
}
