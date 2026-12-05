import { useEffect, useState } from 'react';
import { ZLIB_DOMAINS, saveParam, storedParam, zlibRequest } from './api';
import type { ZlibEnvelope } from './api';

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

const FIELD_KEYS = [
  'query', 'count', 'extensions', 'langs', 'yearFrom', 'yearTo',
  'listQuery', 'listUrl', 'page', 'bookId', 'dateFrom', 'dateTo',
  'eapiBookid', 'eapiHashid', 'eapiMessage', 'eapiOrder', 'eapiLimit', 'switchLanguage',
] as const;

type FieldKey = (typeof FIELD_KEYS)[number];

const FIELD_LABELS: Record<FieldKey, string> = {
  query: '关键词',
  count: '条数',
  extensions: '格式过滤（逗号分隔）',
  langs: '语言过滤（逗号分隔）',
  yearFrom: '年份起',
  yearTo: '年份止',
  listQuery: '书单关键词',
  listUrl: '书单链接或 id',
  page: '页码',
  bookId: '书籍 id/hash',
  dateFrom: '历史起始日',
  dateTo: '历史结束日',
  eapiBookid: 'eAPI bookid',
  eapiHashid: 'eAPI hashid',
  eapiMessage: 'eAPI 搜索词',
  eapiOrder: 'eAPI 排序',
  eapiLimit: 'eAPI 每页数量',
  switchLanguage: '界面语言',
};

const PLACEHOLDERS: Partial<Record<FieldKey, string>> = {
  bookId: '例如 5393918/a28f0c',
  dateFrom: 'YYYY-MM-DD',
  dateTo: 'YYYY-MM-DD',
  eapiBookid: '配合详情/格式/相似接口',
  eapiHashid: '配合详情/格式/相似接口',
  listUrl: '由书单搜索结果填入',
};

const DEFAULTS: Partial<Record<FieldKey, string>> = {
  query: '局外人',
  count: '5',
  listQuery: '文学',
  page: '1',
  dateFrom: '2026-01-01',
};

export default function ZlibApiTester() {
  const [domain, setDomain] = useState(storedParam('domain', ZLIB_DOMAINS[0]));
  const [fields, setFields] = useState<Record<string, string>>(() => {
    const initial: Record<string, string> = {};
    FIELD_KEYS.forEach((key) => {
      initial[key] = storedParam(key, DEFAULTS[key] ?? '');
    });
    return initial;
  });
  const [results, setResults] = useState<Record<string, ZlibEnvelope | null>>({});
  const [active, setActive] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [catalog, setCatalog] = useState<Record<string, string[]>>({});

  useEffect(() => {
    zlibRequest('/api/zlib/eapi')
      .then((payload) => setCatalog((payload.endpoints as Record<string, string[]>) || {}))
      .catch(() => setCatalog({}));
  }, []);

  const setField = (key: FieldKey, value: string) => {
    setFields((prev) => ({ ...prev, [key]: value }));
    saveParam(key, value);
  };

  const run = async (id: string, path: string, params: Record<string, string | number | boolean>, init: RequestInit = {}) => {
    setBusy(id);
    setActive(id);
    try {
      const payload = await zlibRequest(path, { ...params, domain }, init);
      setResults((prev) => ({ ...prev, [id]: payload }));
    } catch (error) {
      setResults((prev) => ({
        ...prev,
        [id]: { ok: false, error: { code: 'network', message: String(error), http_status: 0 } },
      }));
    } finally {
      setBusy(null);
    }
  };

  const searchish = () => ({
    q: fields.query,
    count: fields.count,
    extensions: fields.extensions,
    langs: fields.langs,
    year_from: fields.yearFrom,
    year_to: fields.yearTo,
  });

  const coreButtons: Array<[string, string, () => void]> = [
    ['login', '登录 / 凭据校验', () => run('login', '/api/zlib/login', {}, { method: 'POST' })],
    ['search', '关键词搜索', () => run('search', '/api/zlib/search', searchish())],
    ['limits', '下载限额', () => run('limits', '/api/zlib/limits', {})],
    ['booklists', '书单搜索', () => run('booklists', '/api/zlib/booklists', { q: fields.listQuery, count: fields.count })],
    [
      'books',
      '书单取书',
      () => run('books', '/api/zlib/booklists/books', { list_url: fields.listUrl, page: fields.page }),
    ],
  ];

  const extraButtons: Array<[string, string, () => void]> = [
    [
      'history',
      '下载历史',
      () => run('history', '/api/zlib/history', { page: fields.page, date_from: fields.dateFrom, date_to: fields.dateTo }),
    ],
    [
      'fulltextWords',
      '全文搜索（词）',
      () => run('fulltextWords', '/api/zlib/fulltext', { ...searchish(), words: true }),
    ],
    [
      'fulltextPhrase',
      '全文搜索（短语）',
      () => run('fulltextPhrase', '/api/zlib/fulltext', { ...searchish(), phrase: true }),
    ],
    ['book', '书籍详情', () => run('book', '/api/zlib/book', { book_id: fields.bookId })],
    [
      'booklistsPrivate',
      '私有书单',
      () => run('booklistsPrivate', '/api/zlib/booklists', { q: fields.listQuery, count: fields.count, scope: 'private' }),
    ],
    ['logout', '登出', () => run('logout', '/api/zlib/logout', {}, { method: 'POST' })],
  ];

  const activePayload = active ? results[active] : undefined;
  const items = asRecords(activePayload?.items);
  const limits = activePayload?.limits as Record<string, unknown> | undefined;

  const buttonStyle = {
    padding: '0.4rem 0.8rem',
    fontSize: '0.78rem',
    borderRadius: 6,
  } as const;

  const renderEapi = () => (
    <details style={{ marginTop: '1.2rem' }}>
      <summary style={{ cursor: 'pointer', color: 'var(--text-primary)', fontWeight: 600 }}>
        旧 eAPI 只读接口（{Object.keys(catalog).length} 个）
      </summary>
      <p style={{ fontSize: '0.78rem', color: 'var(--text-secondary)', margin: '0.6rem 0' }}>
        走同一传输层。返回 513 表示被 DiamWall 浏览器校验层拦截，面板会如实显示状态码。
      </p>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.45rem' }}>
        {Object.entries(catalog).map(([name, params]) => (
          <button
            key={name}
            type="button"
            disabled={busy !== null}
            style={buttonStyle}
            title={params.length ? `参数：${params.join(', ')}` : '无参数'}
            onClick={() => {
              const query: Record<string, string> = {};
              params.forEach((param) => {
                const source: Record<string, string> = {
                  switch_language: fields.switchLanguage,
                  order: fields.eapiOrder,
                  page: fields.page,
                  limit: fields.eapiLimit,
                  message: fields.eapiMessage || fields.query,
                  extensions: fields.extensions,
                  languages: fields.langs,
                  yearFrom: fields.yearFrom,
                  yearTo: fields.yearTo,
                  bookid: fields.eapiBookid,
                  hashid: fields.eapiHashid,
                };
                const value = source[param];
                if (value) query[param] = value;
              });
              run(`eapi:${name}`, `/api/zlib/eapi/${name}`, query);
            }}
          >
            {busy === `eapi:${name}` ? '…' : name}
          </button>
        ))}
      </div>
    </details>
  );

  return (
    <section className="glass-panel" style={{ padding: '2rem' }}>
      <h2 style={{ marginBottom: '0.4rem', fontSize: '1.5rem', color: '#f8fafc' }}>API 测试</h2>
      <p style={{ color: 'var(--text-secondary)', fontSize: '0.85rem', marginBottom: '1.2rem' }}>
        直接调用后端异步客户端。下载入口只展示地址，不发起下载。
      </p>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: '0.7rem', marginBottom: '1rem' }}>
        <label style={{ display: 'block' }}>
          <span style={{ fontSize: '0.74rem', color: 'var(--text-secondary)' }}>域名</span>
          <select value={domain} onChange={(e) => { setDomain(e.target.value); saveParam('domain', e.target.value); }} style={fieldStyle}>
            {ZLIB_DOMAINS.map((choice) => (
              <option key={choice} value={choice} style={{ background: '#0f172a' }}>
                {choice}
              </option>
            ))}
          </select>
        </label>
        {FIELD_KEYS.map((key) => (
          <label key={key} style={{ display: 'block' }}>
            <span style={{ fontSize: '0.74rem', color: 'var(--text-secondary)' }}>{FIELD_LABELS[key]}</span>
            <input
              value={fields[key]}
              placeholder={PLACEHOLDERS[key]}
              onChange={(e) => setField(key, e.target.value)}
              style={fieldStyle}
            />
          </label>
        ))}
      </div>

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem' }}>
        {coreButtons.map(([id, label, action]) => (
          <button key={id} type="button" disabled={busy !== null} onClick={action}>
            {busy === id ? '处理中…' : label}
          </button>
        ))}
      </div>

      <div style={{ marginTop: '0.7rem', display: 'flex', flexWrap: 'wrap', gap: '0.5rem' }}>
        {extraButtons.map(([id, label, action]) => (
          <button key={id} type="button" disabled={busy !== null} style={buttonStyle} onClick={action}>
            {busy === id ? '处理中…' : label}
          </button>
        ))}
      </div>

      {renderEapi()}

      {activePayload ? (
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
            margin: '1rem 0',
            color: activePayload.ok ? 'var(--text-secondary)' : 'var(--danger-color)',
          }}
        >
          <span>接口：{active}</span>
          <span>结果：{activePayload.ok ? '成功' : `失败（${activePayload.error?.code ?? 'unknown'}）`}</span>
          <span>域名：{activePayload.domain ?? domain}</span>
          <span>通道：{activePayload.transport ?? '—'}</span>
          <span>HTTP：{activePayload.last_status ?? '—'}</span>
          <span>503 求解：{activePayload.waf_solved ?? 0} 次</span>
          {activePayload.used_browser ? <span style={{ color: 'var(--danger-color)' }}>已降级到浏览器通道</span> : null}
          {!activePayload.ok && activePayload.error?.message ? (
            <span style={{ flexBasis: '100%' }}>{activePayload.error.message}</span>
          ) : null}
        </div>
      ) : null}

      {limits ? (
        <div className="glass-panel" style={{ padding: '1rem', marginBottom: '1rem' }}>
          <div style={{ display: 'flex', gap: '1.6rem', flexWrap: 'wrap' }}>
            <div>
              <div style={{ fontSize: '1.6rem', color: 'var(--accent-color)', fontWeight: 700 }}>{String(limits.daily_remaining ?? '—')}</div>
              <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>今日剩余</div>
            </div>
            <div>
              <div style={{ fontSize: '1.6rem', color: 'var(--text-primary)', fontWeight: 700 }}>
                {String(limits.daily_amount ?? '—')}/{String(limits.daily_allowed ?? '—')}
              </div>
              <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>已用 / 上限</div>
            </div>
            <div>
              <div style={{ fontSize: '0.9rem', color: 'var(--text-primary)', marginTop: 6 }}>{String(limits.source ?? '—')}</div>
              <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>数据来源</div>
            </div>
          </div>
        </div>
      ) : null}

      {items.length ? (
        items.map((item, index) => (
          <ResultCard
            key={`${item.id ?? item.url ?? 'row'}-${index}`}
            title={String(item.name ?? item.title ?? item.url ?? '(无标题)')}
            subtitle={joinList(item.authors) || String(item.description ?? item.date ?? item.author ?? '')}
            image={item.cover ? String(item.cover) : undefined}
            meta={[
              item.extension ? String(item.extension) : '',
              item.size ? String(item.size) : '',
              item.year ? String(item.year) : '',
              item.count ? `${item.count} 本` : '',
              item.views ? `${item.views} 次浏览` : '',
            ].filter(Boolean)}
            downloadUrl={item.download_url ? String(item.download_url) : undefined}
            raw={item}
          />
        ))
      ) : null}

      {activePayload && !items.length && !limits ? (
        <pre
          style={{
            fontSize: '0.74rem',
            overflowX: 'auto',
            maxHeight: 420,
            padding: '0.8rem',
            borderRadius: 8,
            background: 'rgba(0,0,0,0.35)',
            color: activePayload.ok ? 'var(--text-secondary)' : 'var(--danger-color)',
          }}
        >
          {JSON.stringify(activePayload, null, 2)}
        </pre>
      ) : null}

      {active === 'login' && activePayload?.ok ? (
        <ResultCard
          title="登录成功"
          subtitle={`remix_userid: ${String((activePayload as Record<string, unknown>).remix_userid ?? (activePayload.profile as Record<string, unknown> | undefined)?.remix_userid ?? '—')}`}
          raw={activePayload}
        />
      ) : null}
    </section>
  );
}

const fieldStyle = {
  width: '100%',
  background: 'rgba(0,0,0,0.4)',
  border: '1px solid var(--glass-border)',
  borderRadius: 6,
  padding: '0.5rem',
  color: '#fff',
  fontSize: '0.8rem',
  fontFamily: 'inherit',
} as const;
