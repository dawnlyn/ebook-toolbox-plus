import { useEffect, useMemo, useRef, useState } from 'react';
import CoverTile from './CoverTile';
import DownloadBar from './DownloadBar';
import { useDownloadedTokens } from './useDownloadedTokens';
import { useLocalDownloads } from './useLocalDownloads';
import { useSelection } from './useSelection';
import { authorNames, bookKey, zlibRequest } from './api';
import type { Book, ZlibDomain } from './api';

interface HomePageProps {
  domain: ZlibDomain;
  logged: boolean;
  seed: { query: string; nonce: number };
  onOpenBook: (url: string) => void;
  onAuthor: (name: string) => void;
}

interface Filters {
  exact: boolean;
  count: string;
  extensions: string;
  langs: string;
  yearFrom: string;
  yearTo: string;
}

const DEFAULT_FILTERS: Filters = {
  exact: false,
  count: '24',
  extensions: '',
  langs: '',
  yearFrom: '',
  yearTo: '',
};

export default function HomePage({ domain, logged, seed, onOpenBook, onAuthor }: HomePageProps) {
  const [mode, setMode] = useState<'normal' | 'fulltext'>('normal');
  const [phrase, setPhrase] = useState(false);
  const [query, setQuery] = useState('');
  const [filters, setFilters] = useState<Filters>(DEFAULT_FILTERS);
  const [books, setBooks] = useState<Book[]>([]);
  const [source, setSource] = useState<'search' | 'recommended'>('recommended');
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const lastSeed = useRef(0);
  const started = useRef(false);
  const [loadedDomain, setLoadedDomain] = useState<string | null>(null);
  const { selected, toggle, applyTo, invert, clear } = useSelection();
  const { tokens, reload } = useDownloadedTokens(domain, logged);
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

  const describe = (payload: {
    ok: boolean;
    error?: { code: string; message: string };
    last_status?: number | null;
  }) => {
    if (payload.ok) {
      setStatus(null);
      return true;
    }
    const http = payload.last_status ? ` HTTP ${payload.last_status}` : '';
    setStatus(`${payload.error?.code ?? 'unknown'}${http}：${payload.error?.message ?? '请求失败'}`);
    return false;
  };

  const loadRecommended = async () => {
    setBusy(true);
    try {
      const payload = await zlibRequest('/api/zlib/recommended', { domain, limit: 24 });
      if (describe(payload)) {
        setBooks(payload.items ?? []);
        setSource('recommended');
        setLoadedDomain(domain);
        clear();
      }
    } finally {
      setBusy(false);
    }
  };

  const runSearch = async (
    text: string,
    activeFilters: Filters,
    activeMode: 'normal' | 'fulltext',
    usePhrase: boolean
  ) => {
    if (!text.trim()) return;
    setBusy(true);
    try {
      const params: Record<string, string | number | boolean> = {
        q: text,
        count: activeFilters.count || 24,
        extensions: activeFilters.extensions,
        langs: activeFilters.langs,
        year_from: activeFilters.yearFrom,
        year_to: activeFilters.yearTo,
        exact: activeFilters.exact,
      };
      const payload =
        activeMode === 'fulltext'
          ? await zlibRequest('/api/zlib/fulltext', { ...params, phrase: usePhrase, words: !usePhrase })
          : await zlibRequest('/api/zlib/search', params);

      if (describe(payload)) {
        const found = payload.items ?? [];
        setBooks(found);
        setSource('search');
        setLoadedDomain(domain);
        clear();
        if (!found.length) setStatus('没有匹配结果。');
      }
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!logged || started.current) return undefined;
    started.current = true;
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) void loadRecommended();
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [logged]);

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

  const refresh = () => {
    void reload();
    if (source === 'search' && query.trim()) void runSearch(query, filters, mode, phrase);
    else void loadRecommended();
  };

  useEffect(() => {
    if (!seed.nonce || seed.nonce === lastSeed.current) return;
    lastSeed.current = seed.nonce;
    setQuery(seed.query);
    setMode('normal');
    void runSearch(seed.query, DEFAULT_FILTERS, 'normal', false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed.nonce]);

  const submit = () => void runSearch(query, filters, mode, phrase);

  const set = (key: keyof Filters, value: string | boolean) => {
    setFilters((prev) => ({ ...prev, [key]: value }));
  };

  return (
    <section className="glass-panel" style={{ padding: '1.4rem' }}>
      <div className="page-head">
        <h2>首页</h2>
        <div className="seg">
          <button type="button" className={mode === 'normal' ? 'on' : ''} onClick={() => setMode('normal')}>
            普通搜索
          </button>
          <button type="button" className={mode === 'fulltext' ? 'on' : ''} onClick={() => setMode('fulltext')}>
            全文搜索
          </button>
        </div>
      </div>

      <div className="search-row">
        <input
          className="search-bar"
          type="text"
          value={query}
          placeholder={mode === 'fulltext' ? '输入关键词或短语' : '输入书名，或 author:作者名'}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') submit();
          }}
        />
        <button type="button" onClick={submit} disabled={busy || !query.trim() || !logged}>
          {busy ? '搜索中…' : '搜索'}
        </button>
        {source === 'search' ? (
          <button type="button" onClick={() => void loadRecommended()} disabled={busy || !logged}>
            看推荐
          </button>
        ) : null}
        <button type="button" onClick={refresh} disabled={busy || !logged}>
          刷新
        </button>
      </div>

      <div className="filters">
        {mode === 'fulltext' ? (
          <label className="field" style={{ minWidth: 190 }}>
            <span>全文匹配方式</span>
            <select value={phrase ? 'phrase' : 'words'} onChange={(event) => setPhrase(event.target.value === 'phrase')}>
              <option value="words">按词匹配</option>
              <option value="phrase">按短语匹配</option>
            </select>
          </label>
        ) : null}
        <label className="field" style={{ minWidth: 110 }}>
          <span>返回条数</span>
          <input type="number" min={1} max={50} value={filters.count} onChange={(event) => set('count', event.target.value)} />
        </label>
        <label className="field" style={{ minWidth: 150 }}>
          <span>格式（逗号分隔）</span>
          <input
            type="text"
            placeholder="epub,pdf,mobi"
            value={filters.extensions}
            onChange={(event) => set('extensions', event.target.value)}
          />
        </label>
        <label className="field" style={{ minWidth: 150 }}>
          <span>语言（逗号分隔）</span>
          <input
            type="text"
            placeholder="chinese,english"
            value={filters.langs}
            onChange={(event) => set('langs', event.target.value)}
          />
        </label>
        <label className="field" style={{ minWidth: 96 }}>
          <span>年份起</span>
          <input type="number" value={filters.yearFrom} onChange={(event) => set('yearFrom', event.target.value)} />
        </label>
        <label className="field" style={{ minWidth: 96 }}>
          <span>年份止</span>
          <input type="number" value={filters.yearTo} onChange={(event) => set('yearTo', event.target.value)} />
        </label>
        <label className="field" style={{ minWidth: 110 }}>
          <span>精确匹配</span>
          <input type="checkbox" checked={filters.exact} onChange={(event) => set('exact', event.target.checked)} />
        </label>
      </div>

      {!logged ? <div className="notice">请先在顶栏登录，登录后这里会显示推荐内容。</div> : null}
      {stale ? <div className="notice">站点已切换为 {domain}，下方仍是 {loadedDomain} 的结果，点「刷新」重新获取。</div> : null}
      {logged && status ? <div className={source === 'search' && books.length === 0 ? 'notice bad' : 'notice'}>{status}</div> : null}

      {logged && books.length ? (
        <>
          <div style={{ fontSize: '0.76rem', color: 'var(--text-secondary)', marginBottom: '0.6rem' }}>
            {source === 'recommended' ? '推荐内容' : '搜索结果'} · {books.length} 本
          </div>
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
        </>
      ) : null}

      {logged && !books.length && !busy ? <div className="empty">还没有内容，试试搜索。</div> : null}
    </section>
  );
}
