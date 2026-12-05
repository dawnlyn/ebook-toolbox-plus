import { useEffect, useState } from 'react';
import CoverTile from './CoverTile';
import { authorNames, zlibRequest } from './api';
import type { Book, ZlibDomain } from './api';

interface Props {
  domain: ZlibDomain;
  logged: boolean;
  onOpenBook: (url: string) => void;
  onOpenBooklist: (url: string) => void;
  onAuthor: (name: string) => void;
}

export default function BooklistsPage({ domain, logged, onOpenBook, onOpenBooklist, onAuthor }: Props) {
  const [query, setQuery] = useState('文学');
  const [scope, setScope] = useState<'public' | 'private'>('public');
  const [lists, setLists] = useState<Book[]>([]);
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadedDomain, setLoadedDomain] = useState<string | null>(null);

  const load = async () => {
    setBusy(true);
    try {
      const payload = await zlibRequest('/api/zlib/booklists', { q: query, count: 10, scope, domain });
      if (payload.ok) {
        setLists(payload.items ?? []);
        setLoadedDomain(domain);
        setStatus(payload.items?.length ? null : '没有匹配的书单。');
      } else {
        setLists([]);
        setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '请求失败'}`);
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
      if (alive) void load();
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [logged, scope]);

  const stale = loadedDomain !== null && loadedDomain !== domain;

  return (
    <section className="glass-panel" style={{ padding: '1.4rem' }}>
      <div className="page-head">
        <h2>书单</h2>
        <div className="seg">
          <button type="button" className={scope === 'public' ? 'on' : ''} onClick={() => setScope('public')}>
            公共书单
          </button>
          <button type="button" className={scope === 'private' ? 'on' : ''} onClick={() => setScope('private')}>
            我的书单
          </button>
        </div>
      </div>

      <div className="search-row">
        <input
          className="search-bar"
          type="text"
          value={query}
          placeholder="书单关键词"
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') void load();
          }}
        />
        <button type="button" onClick={() => void load()} disabled={busy || !logged}>
          {busy ? '读取中…' : '搜索书单'}
        </button>
      </div>

      {!logged ? <div className="notice">请先在顶栏登录。</div> : null}
      {stale ? <div className="notice">站点已切换为 {domain}，下方仍是 {loadedDomain} 的结果，点「刷新」重新获取。</div> : null}
      {logged && status ? <div className="notice">{status}</div> : null}

      <div className="list-block" style={{ display: logged ? undefined : 'none' }}>
        {lists.map((entry, index) => {
          const authors = authorNames(entry);
          const preview = ((entry.books_lazy as Book[] | undefined) ?? []).slice(0, 9);
          return (
            <article className="list-item" key={`${entry.url ?? 'list'}-${index}`}>
              <div className="list-head">
                <span className="title" onClick={() => entry.url && onOpenBooklist(String(entry.url))}>
                  {String(entry.name ?? '(未命名书单)')}
                </span>
                {authors.length ? (
                  <button type="button" className="link meta" onClick={() => onAuthor(authors[0])}>
                    {authors[0]}
                  </button>
                ) : null}
                <span className="meta">{entry.count ? `${entry.count} 本` : '数量未知'}</span>
                <span className="meta">{entry.views ? `${entry.views} 次浏览` : ''}</span>
              </div>
              {preview.length ? (
                <div className="book-wall single-row">
                  {preview.map((book, position) => (
                    <CoverTile
                      key={`${book.url ?? 'lazy'}-${position}`}
                      book={book}
                      showMeta={false}
                      onOpen={() => book.url && onOpenBook(String(book.url))}
                    />
                  ))}
                </div>
              ) : (
                <div style={{ fontSize: '0.76rem', color: 'var(--text-secondary)' }}>该书单没有封面预览。</div>
              )}
              {entry.description ? (
                <p style={{ marginTop: '0.6rem', fontSize: '0.78rem', color: 'var(--text-secondary)' }}>
                  {String(entry.description)}
                </p>
              ) : null}
            </article>
          );
        })}
      </div>
    </section>
  );
}
