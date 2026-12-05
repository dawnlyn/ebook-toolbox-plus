import { useState } from 'react';
import {
  ZLIB_DOMAINS,
  saveParam,
  storedParam,
  zlibRequest,
} from './api';
import type { ZlibEnvelope } from './api';

type Section = 'login' | 'search' | 'limits' | 'booklists' | 'books';

interface CardProps {
  title: string;
  subtitle?: string;
  image?: string;
  meta?: string[];
  downloadUrl?: string;
  raw: unknown;
}

function ResultCard({ title, subtitle, image, meta, downloadUrl, raw }: CardProps) {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    if (!downloadUrl) return;
    try {
      await navigator.clipboard.writeText(downloadUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="glass-panel" style={{ padding: '1rem', marginBottom: '0.75rem' }}>
      <div style={{ display: 'flex', gap: '0.9rem', alignItems: 'flex-start' }}>
        {image ? (
          <img
            src={image}
            alt=""
            loading="lazy"
            style={{ width: 56, height: 80, objectFit: 'cover', borderRadius: 6, background: 'rgba(0,0,0,0.35)' }}
          />
        ) : null}
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ color: 'var(--text-primary)', fontWeight: 600, lineHeight: 1.35 }}>{title}</div>
          {subtitle ? (
            <div style={{ color: 'var(--text-secondary)', fontSize: '0.82rem', marginTop: 2 }}>{subtitle}</div>
          ) : null}
          {meta && meta.length ? (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem', marginTop: '0.5rem' }}>
              {meta.map((chunk) => (
                <span
                  key={chunk}
                  style={{
                    fontSize: '0.72rem',
                    padding: '0.15rem 0.5rem',
                    borderRadius: 999,
                    border: '1px solid var(--glass-border)',
                    color: 'var(--text-secondary)',
                  }}
                >
                  {chunk}
                </span>
              ))}
            </div>
          ) : null}
          {downloadUrl ? (
            <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '0.6rem' }}>
              <code style={{ fontSize: '0.72rem', color: 'var(--accent-color)', wordBreak: 'break-all', flex: 1 }}>
                {downloadUrl}
              </code>
              <button type="button" onClick={copy} style={{ padding: '0.2rem 0.6rem', fontSize: '0.72rem' }}>
                {copied ? '已复制' : '复制地址'}
              </button>
            </div>
          ) : null}
          <details style={{ marginTop: '0.6rem' }}>
            <summary style={{ cursor: 'pointer', fontSize: '0.75rem', color: 'var(--text-secondary)' }}>原始 JSON</summary>
            <pre style={{ fontSize: '0.7rem', overflowX: 'auto', color: 'var(--text-secondary)', marginTop: 4 }}>
              {JSON.stringify(raw, null, 2)}
            </pre>
          </details>
        </div>
      </div>
    </div>
  );
}

function asRecords(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value) ? (value as Record<string, unknown>[]) : [];
}

function joinList(value: unknown): string {
  if (Array.isArray(value)) return value.map(String).join(' · ');
  if (typeof value === 'string') return value;
  return '';
}

export default function ZlibApiTester() {
  const [domain, setDomain] = useState(storedParam('domain', ZLIB_DOMAINS[0]));
  const [query, setQuery] = useState(storedParam('query', '局外人'));
  const [count, setCount] = useState(storedParam('count', '5'));
  const [extensions, setExtensions] = useState(storedParam('extensions', ''));
  const [listQuery, setListQuery] = useState(storedParam('list_query', '文学'));
  const [listUrl, setListUrl] = useState(storedParam('list_url', ''));
  const [page, setPage] = useState(storedParam('page', '1'));
  const [busy, setBusy] = useState<Section | null>(null);
  const [outcome, setOutcome] = useState<Record<Section, ZlibEnvelope | null>>({
    login: null,
    search: null,
    limits: null,
    booklists: null,
    books: null,
  });

  const last = (Object.values(outcome).reverse().find(Boolean) || null) as ZlibEnvelope | null;

  const run = async (section: Section, path: string, params: Record<string, string | number | boolean>, init: RequestInit = {}) => {
    setBusy(section);
    try {
      const payload = await zlibRequest(path, { ...params, domain }, init);
      setOutcome((prev) => ({ ...prev, [section]: payload }));
    } catch (error) {
      setOutcome((prev) => ({
        ...prev,
        [section]: {
          ok: false,
          error: { code: 'network', message: String(error), http_status: 0 },
        },
      }));
    } finally {
      setBusy(null);
    }
  };

  const bind = (key: string, value: string, setter: (next: string) => void) => {
    setter(value);
    saveParam(key, value);
  };

  const field = {
    width: '100%',
    background: 'rgba(0,0,0,0.4)',
    border: '1px solid var(--glass-border)',
    borderRadius: 6,
    padding: '0.55rem',
    color: '#fff',
    fontSize: '0.82rem',
    fontFamily: 'inherit',
  } as const;

  const books = asRecords(outcome.search?.items);
  const booklists = asRecords(outcome.booklists?.items);
  const feedBooks = asRecords(outcome.books?.items);

  return (
    <section className="glass-panel" style={{ padding: '2rem' }}>
      <h2 style={{ marginBottom: '0.4rem', fontSize: '1.5rem', color: '#f8fafc' }}>API 测试</h2>
      <p style={{ color: 'var(--text-secondary)', fontSize: '0.85rem', marginBottom: '1.2rem' }}>
        直接调用后端异步客户端，验证 Z-Library 接口连通性与返回结构。下载入口只展示地址，不会发起下载。
      </p>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: '0.8rem', marginBottom: '1rem' }}>
        <label style={{ display: 'block' }}>
          <span style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>域名</span>
          <select value={domain} onChange={(e) => bind('domain', e.target.value, setDomain)} style={field}>
            {ZLIB_DOMAINS.map((choice) => (
              <option key={choice} value={choice} style={{ background: '#0f172a' }}>
                {choice}
              </option>
            ))}
          </select>
        </label>
        <label style={{ display: 'block' }}>
          <span style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>搜索关键词</span>
          <input value={query} onChange={(e) => bind('query', e.target.value, setQuery)} style={field} />
        </label>
        <label style={{ display: 'block' }}>
          <span style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>返回条数</span>
          <input value={count} onChange={(e) => bind('count', e.target.value, setCount)} style={field} />
        </label>
        <label style={{ display: 'block' }}>
          <span style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>格式过滤（逗号分隔，可空）</span>
          <input value={extensions} onChange={(e) => bind('extensions', e.target.value, setExtensions)} placeholder="epub,pdf" style={field} />
        </label>
        <label style={{ display: 'block' }}>
          <span style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>书单关键词</span>
          <input value={listQuery} onChange={(e) => bind('list_query', e.target.value, setListQuery)} style={field} />
        </label>
        <label style={{ display: 'block' }}>
          <span style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>书单链接或 id</span>
          <input value={listUrl} onChange={(e) => bind('list_url', e.target.value, setListUrl)} placeholder="点击书单卡片的「取这些书」自动填入" style={field} />
        </label>
        <label style={{ display: 'block' }}>
          <span style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>页码</span>
          <input value={page} onChange={(e) => bind('page', e.target.value, setPage)} style={field} />
        </label>
      </div>

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.6rem', marginBottom: '1rem' }}>
        <button type="button" disabled={busy !== null} onClick={() => run('login', '/api/zlib/login', {}, { method: 'POST' })}>
          {busy === 'login' ? '登录中…' : '1 · 登录 / 凭据校验'}
        </button>
        <button type="button" disabled={busy !== null} onClick={() => run('search', '/api/zlib/search', { q: query, count, extensions })}>
          {busy === 'search' ? '搜索中…' : '2 · 关键词搜索'}
        </button>
        <button type="button" disabled={busy !== null} onClick={() => run('limits', '/api/zlib/limits', {})}>
          {busy === 'limits' ? '读取中…' : '3 · 下载限额'}
        </button>
        <button type="button" disabled={busy !== null} onClick={() => run('booklists', '/api/zlib/booklists', { q: listQuery, count })}>
          {busy === 'booklists' ? '读取中…' : '4 · 书单搜索'}
        </button>
        <button
          type="button"
          disabled={busy !== null || !listUrl}
          onClick={() => run('books', '/api/zlib/booklists/books', { list_url: listUrl, page })}
        >
          {busy === 'books' ? '读取中…' : '5 · 书单取书'}
        </button>
      </div>

      {last ? (
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            gap: '0.5rem',
            alignItems: 'center',
            fontSize: '0.75rem',
            padding: '0.5rem 0.7rem',
            borderRadius: 8,
            border: '1px solid var(--glass-border)',
            marginBottom: '1rem',
            color: last.ok ? 'var(--text-secondary)' : 'var(--danger-color)',
          }}
        >
          <span>结果：{last.ok ? '成功' : `失败（${last.error?.code ?? 'unknown'}）`}</span>
          <span>域名：{last.domain ?? domain}</span>
          <span>通道：{last.transport ?? '—'}</span>
          <span>HTTP：{last.last_status ?? '—'}</span>
          <span>503 求解：{last.waf_solved ?? 0} 次</span>
          {last.used_browser ? <span style={{ color: 'var(--danger-color)' }}>已降级到浏览器通道</span> : null}
          {!last.ok && last.error?.message ? <span style={{ flexBasis: '100%' }}>{last.error.message}</span> : null}
        </div>
      ) : null}

      {outcome.limits?.ok && outcome.limits.limits ? (
        <div className="glass-panel" style={{ padding: '1rem', marginBottom: '1rem' }}>
          {(() => {
            const limits = outcome.limits?.limits as Record<string, unknown> | undefined;
            return (
              <div style={{ display: 'flex', gap: '1.6rem', flexWrap: 'wrap' }}>
                <div>
                  <div style={{ fontSize: '1.6rem', color: 'var(--accent-color)', fontWeight: 700 }}>
                    {String(limits?.daily_remaining ?? '—')}
                  </div>
                  <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>今日剩余</div>
                </div>
                <div>
                  <div style={{ fontSize: '1.6rem', color: 'var(--text-primary)', fontWeight: 700 }}>
                    {String(limits?.daily_amount ?? '—')}/{String(limits?.daily_allowed ?? '—')}
                  </div>
                  <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>已用 / 上限</div>
                </div>
                <div>
                  <div style={{ fontSize: '0.9rem', color: 'var(--text-primary)', marginTop: 6 }}>{String(limits?.source ?? '—')}</div>
                  <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>数据来源</div>
                </div>
                <div style={{ flexBasis: '100%', fontSize: '0.78rem', color: 'var(--text-secondary)' }}>
                  重置：{String(limits?.daily_reset || '未提供')}
                </div>
              </div>
            );
          })()}
        </div>
      ) : null}

      {outcome.login?.ok ? (
        <ResultCard
          title="登录成功"
          subtitle={`remix_userid: ${String((outcome.login as Record<string, unknown>).remix_userid ?? '—')}`}
          meta={[
            `remix_userkey ${String((outcome.login as Record<string, unknown>).remix_userkey_masked || '未获取')}`,
            `通道 ${String(outcome.login.transport ?? '—')}`,
          ]}
          raw={outcome.login}
        />
      ) : null}

      {books.map((book, index) => (
        <ResultCard
          key={`${book.id ?? 'row'}-${index}`}
          title={String(book.name ?? '(无标题)')}
          subtitle={joinList(book.authors)}
          image={book.cover ? String(book.cover) : undefined}
          meta={[
            book.extension ? String(book.extension) : '',
            book.size ? String(book.size) : '',
            book.year ? String(book.year) : '',
            book.language ? String(book.language) : '',
            book.quality ? `质量 ${book.quality}` : '',
          ].filter(Boolean)}
          downloadUrl={book.download_url ? String(book.download_url) : undefined}
          raw={book}
        />
      ))}

      {booklists.map((list, index) => (
        <ResultCard
          key={`${list.url ?? 'list'}-${index}`}
          title={String(list.name ?? '(未命名书单)')}
          subtitle={String(list.description ?? '')}
          image={list.cover ? String(list.cover) : undefined}
          meta={[
            list.count ? `${list.count} 本` : '',
            list.views ? `${list.views} 次浏览` : '',
            `预览 ${asRecords(list.books_lazy).length} 张封面`,
          ].filter(Boolean)}
          raw={{ name: list.name, url: list.url, count: list.count, books_lazy: asRecords(list.books_lazy).length }}
        />
      ))}
      {booklists.length ? (
        <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)', marginBottom: '0.8rem' }}>
          复制书单链接填入上方输入框后点「5 · 书单取书」。
        </div>
      ) : null}

      {feedBooks.map((book, index) => (
        <ResultCard
          key={`${book.id ?? 'feed'}-${index}`}
          title={String(book.name ?? '(无标题)')}
          subtitle={joinList(book.authors)}
          image={book.cover ? String(book.cover) : undefined}
          meta={[
            book.extension ? String(book.extension) : '',
            book.size ? String(book.size) : '',
            book.year ? String(book.year) : '',
          ].filter(Boolean)}
          downloadUrl={book.download_url ? String(book.download_url) : undefined}
          raw={book}
        />
      ))}
    </section>
  );
}
