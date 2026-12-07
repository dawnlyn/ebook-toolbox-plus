import { useCallback, useEffect, useRef, useState } from 'react';
import CoverTile from './CoverTile';
import { useDownloadedTokens } from './useDownloadedTokens';
import { useLocalDownloads } from './useLocalDownloads';
import { authorNames, queueDownloads, zlibRequest } from './api';
import type { Book, ZlibDomain } from './api';

interface Props {
  token: string;
  domain: ZlibDomain;
  logged: boolean;
  onAuthor: (name: string) => void;
}

const HIDDEN_FIELDS = new Set([
  'url',
  'name',
  'authors',
  'description',
  'rating',
  'download_url',
  'cover',
  'categories_url',
]);

const LABELS: Record<string, string> = {
  content_type: '内容类型',
  year: '年份',
  edition: '版本',
  publisher: '出版社',
  language: '语言',
  pages: '页数',
  series: '丛书',
  extension: '格式',
  size: '大小',
  categories: '分类',
  isbn: 'ISBN',
  'ISBN, ASIN, ISSN': 'ISBN/ASIN/ISSN',
  ipfs_cid: 'IPFS CID',
  ipfs_cid_blake2b: 'IPFS CID (Blake2b)',
};

export default function BookDetailPage({ token, domain, logged, onAuthor }: Props) {
  const [book, setBook] = useState<Book | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [similar, setSimilar] = useState<Book[]>([]);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [loadedDomain, setLoadedDomain] = useState<string | null>(null);
  const started = useRef(false);
  const { tokens } = useDownloadedTokens(domain, logged);
  const local = useLocalDownloads();

  useEffect(() => {
    const title = book ? String(book.name ?? book.title ?? '') : '';
    if (!token || !title) return undefined;
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) void local.mark([{ key: token, title, authors: authorNames(book as Book) }]);
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, book]);

  const load = useCallback(async () => {
    setBusy(true);
    try {
      const payload = await zlibRequest('/api/zlib/book', { book_id: token, domain });
      if (payload.ok) {
        setBook((payload.book as Book) ?? null);
        setLoadedDomain(domain);
        setStatus(null);
      } else {
        setStatus(`${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '读取失败'}`);
      }
    } finally {
      setBusy(false);
    }
  }, [token, domain]);

  useEffect(() => {
    if (!logged || !token || started.current) return undefined;
    started.current = true;
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) void load();
    });
    return () => {
      alive = false;
    };
  }, [logged, token, load]);

  const loadSimilar = async () => {
    const numeric = book?.id != null ? String(book.id) : '';
    const hash = book?.hash ? String(book.hash) : '';
    const fromUrl = String(book?.url ?? '');
    const id = numeric || (fromUrl.match(/\/book\/([0-9a-zA-Z]{10})\//)?.[1] ?? '');
    if (!id && !hash) {
      setNote('该书没有可用于相似推荐的标识。');
      return;
    }
    setBusy(true);
    try {
      const payload = await zlibRequest('/api/zlib/eapi/similar', { bookid: id, hashid: hash });
      const records = (payload.result as { books?: Book[] })?.books ?? [];
      if (payload.ok && records.length) {
        setSimilar(records.map((entry) => ({ ...entry, name: entry.title }) as Book));
        setNote(null);
      } else {
        setSimilar([]);
        setNote(payload.ok ? '没有获取到关联推荐。' : `${payload.error?.code}：${payload.error?.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  const download = async () => {
    if (!book?.download_url) return;
    setBusy(true);
    setNote(null);
    try {
      const payload = await queueDownloads(
        [
          {
            link: String(book.download_url),
            filename_hint: String(book.name ?? ''),
            authors: authorNames(book),
            book_ref: String(book.url ?? ''),
            book_id: book.id ?? '',
            title: String(book.name ?? book.title ?? ''),
          },
        ],
        domain
      );
      setNote(
        payload.ok
          ? `已加入下载队列，编号 ${((payload.ids as number[]) ?? []).join('、')}，进度见左侧「下载列表」`
          : `${payload.error?.code ?? 'unknown'}：${payload.error?.message ?? '入队失败'}`
      );
    } finally {
      setBusy(false);
    }
  };

  const stale = loadedDomain !== null && loadedDomain !== domain;

  const authors = book ? authorNames(book) : [];
  const extras = book
    ? Object.entries(book).filter(([key, value]) => !HIDDEN_FIELDS.has(key) && value !== '' && value != null)
    : [];

  return (
    <section className="glass-panel" style={{ padding: '1.4rem' }}>
      <div className="page-head">
        <h2>书籍详情</h2>
        <div style={{ display: 'flex', gap: '0.6rem', alignItems: 'center' }}>
          <span style={{ fontSize: '0.74rem', color: 'var(--text-secondary)' }}>{token}</span>
          <button type="button" onClick={() => void load()} disabled={busy || !token}>
            刷新
          </button>
        </div>
      </div>

      {!logged ? <div className="notice">请先在顶栏登录。</div> : null}
      {stale ? <div className="notice">站点已切换为 {domain}，本页仍是 {loadedDomain} 的结果，点「刷新」重新获取。</div> : null}
      {logged && !token ? <div className="notice bad">缺少书籍标识。</div> : null}
      {status ? <div className="notice bad">{status}</div> : null}
      {note ? <div className="notice">{note}</div> : null}
      {busy && !book ? <div className="notice">读取中…</div> : null}

      {book ? (
        <>
          <div className="detail-top">
            <CoverTile book={book} size="lg" showMeta={false} downloaded={tokens.has(token)} local={local.keys.has(token)} />
            <div className="detail-lines">
              <div className="detail-line">
                <span className="k">标题</span>
                <span className="v" style={{ fontSize: '1.05rem', fontWeight: 600 }}>
                  {String(book.name ?? '(无标题)')}
                </span>
              </div>
              <div className="detail-line">
                <span className="k">作者</span>
                <span className="v">
                  {authors.length
                    ? authors.map((author, index) => (
                        <span key={author}>
                          <button type="button" className="link" onClick={() => onAuthor(author)}>
                            {author}
                          </button>
                          {index < authors.length - 1 ? ' / ' : ''}
                        </span>
                      ))
                    : '作者未知'}
                </span>
              </div>
              <div className="detail-line">
                <span className="k">下载</span>
                <span className="v">
                  {book.download_url ? (
                    <button type="button" onClick={() => void download()} disabled={busy}>
                      {busy ? '下载中…' : '下载到本地'}
                    </button>
                  ) : (
                    <span style={{ color: 'var(--text-secondary)' }}>该页没有可用下载入口</span>
                  )}
                </span>
              </div>
              <div className="detail-line">
                <span className="k">评分</span>
                <span className="v">{book.rating ? String(book.rating) : '—'}</span>
              </div>
              <div className="detail-line">
                <span className="k">简介</span>
                <span className="v" style={{ whiteSpace: 'pre-wrap' }}>
                  {book.description ? String(book.description) : '该书籍页面没有提供简介。'}
                </span>
              </div>

              {extras.length ? (
                <div className="detail-grid">
                  {extras.map(([key, value]) => (
                    <div className="detail-line" key={key}>
                      <span className="k">{LABELS[key] ?? key}</span>
                      <span className="v">
                        {key === 'categories' && book.categories_url ? (
                          <span style={{ wordBreak: 'break-word' }}>{String(value)}</span>
                        ) : Array.isArray(value) ? (
                          value.join(', ')
                        ) : (
                          <span style={{ wordBreak: 'break-word' }}>{String(value)}</span>
                        )}
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          </div>

          <div style={{ marginTop: '1.4rem' }}>
            <div className="page-head">
              <h2 style={{ fontSize: '1.05rem' }}>关联推荐</h2>
              <button type="button" onClick={() => void loadSimilar()} disabled={busy}>
                {similar.length ? '重新加载' : '尝试加载关联推荐'}
              </button>
            </div>
            {similar.length ? (
              <div className="book-wall">
                {similar.map((entry, index) => (
                  <CoverTile key={`${entry.id ?? 'sim'}-${index}`} book={entry} />
                ))}
              </div>
            ) : (
              <div style={{ fontSize: '0.78rem', color: 'var(--text-secondary)' }}>
                关联推荐依赖站点接口，若被拦截将保持为空。
              </div>
            )}
          </div>
        </>
      ) : null}
    </section>
  );
}
