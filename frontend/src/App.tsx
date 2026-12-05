import { useState } from 'react';
import './App.css';
import AccountBar from './AccountBar';
import BookDetailPage from './BookDetailPage';
import BooklistDetailPage from './BooklistDetailPage';
import BooklistsPage from './BooklistsPage';
import HistoryPage from './HistoryPage';
import HomePage from './HomePage';
import PlaceholderPage from './PlaceholderPage';
import ToolsPage from './ToolsPage';
import { storedParam, saveParam, ZLIB_DOMAINS } from './api';
import type { ZlibDomain } from './api';

type PageKey = 'home' | 'booklists' | 'history' | 'profile' | 'settings' | 'tools' | 'book' | 'booklist';

interface Route {
  page: PageKey;
  token?: string;
  listUrl?: string;
}

const NAV: Array<[PageKey, string]> = [
  ['home', '首页'],
  ['booklists', '书单'],
  ['history', '下载历史'],
  ['profile', '个人信息'],
  ['settings', '设置'],
  ['tools', '工具'],
];

function tokenFromUrl(url: string): string {
  const part = url.split('/book/')[1];
  return part ? part.split('/')[0].split('?')[0] : '';
}

export default function App() {
  const stored = storedParam('domain', ZLIB_DOMAINS[0]);
  const [domain, setDomain] = useState<ZlibDomain>(
    (ZLIB_DOMAINS as readonly string[]).includes(stored) ? (stored as ZlibDomain) : 'z-library.sk'
  );
  const [route, setRoute] = useState<Route>({ page: 'home' });
  const [logged, setLogged] = useState(false);
  const [seed, setSeed] = useState({ query: '', nonce: 0 });
  const [origin, setOrigin] = useState<PageKey>('home');

  const go = (page: PageKey) => {
    setRoute({ page });
    setOrigin(page);
  };

  const openBook = (url: string) => {
    const token = tokenFromUrl(url);
    if (token) setRoute({ page: 'book', token });
  };

  const openBooklist = (url: string) => setRoute({ page: 'booklist', listUrl: url });

  const searchAuthor = (name: string) => {
    const trimmed = name.trim();
    if (!trimmed) return;
    setRoute({ page: 'home' });
    setOrigin('home');
    setSeed((prev) => ({ query: `author:${trimmed}`, nonce: prev.nonce + 1 }));
  };

  const changeDomain = (next: ZlibDomain) => {
    setDomain(next);
    saveParam('domain', next);
  };

  const detail = route.page === 'book' || route.page === 'booklist';
  const activeKey: PageKey = detail ? origin : route.page;

  return (
    <div className="shell">
      <nav className="glass-panel side-nav">
        <h1>Ebook Toolbox</h1>
        {NAV.map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={activeKey === key ? 'nav-item active' : 'nav-item'}
            onClick={() => go(key)}
          >
            {label}
          </button>
        ))}
        <div style={{ marginTop: 'auto', fontSize: '0.7rem', color: 'var(--text-secondary)' }}>
          {logged ? `已连接 ${domain}` : `未登录 · ${domain}`}
        </div>
      </nav>

      <div className="main-col">
        <AccountBar
          domain={domain}
          onDomainChange={changeDomain}
          onLoginState={(next) => setLogged(next)}
          logged={logged}
        />

        <div className="page-scroll">
          {detail ? (
            <div style={{ marginBottom: '0.7rem' }}>
              <button type="button" className="link" onClick={() => go(origin)}>
                ← 返回{NAV.find(([key]) => key === origin)?.[1] ?? '上一页'}
              </button>
            </div>
          ) : null}

          {route.page === 'home' ? (
            <HomePage domain={domain} logged={logged} seed={seed} onOpenBook={openBook} onAuthor={searchAuthor} />
          ) : null}

          {route.page === 'booklists' ? (
            <BooklistsPage
              domain={domain}
              logged={logged}
              onOpenBook={openBook}
              onOpenBooklist={openBooklist}
              onAuthor={searchAuthor}
            />
          ) : null}

          {route.page === 'history' ? (
            <HistoryPage domain={domain} logged={logged} onOpenBook={openBook} />
          ) : null}

          {route.page === 'book' ? (
            <BookDetailPage
              key={route.token}
              token={route.token ?? ''}
              domain={domain}
              logged={logged}
              onAuthor={searchAuthor}
            />
          ) : null}

          {route.page === 'booklist' ? (
            <BooklistDetailPage
              key={route.listUrl}
              listUrl={route.listUrl ?? ''}
              domain={domain}
              logged={logged}
              onOpenBook={openBook}
              onAuthor={searchAuthor}
            />
          ) : null}

          {route.page === 'profile' ? <PlaceholderPage title="个人信息" /> : null}
          {route.page === 'settings' ? <PlaceholderPage title="设置" /> : null}
          {route.page === 'tools' ? <ToolsPage domain={domain} /> : null}
        </div>
      </div>
    </div>
  );
}
