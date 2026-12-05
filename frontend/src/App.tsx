import { useState } from 'react';
import './App.css';
import AccountBar from './AccountBar';
import BookDetailPage from './BookDetailPage';
import BooklistDetailPage from './BooklistDetailPage';
import BooklistsPage from './BooklistsPage';
import DownloadsPage from './DownloadsPage';
import HistoryPage from './HistoryPage';
import HomePage from './HomePage';
import PlaceholderPage from './PlaceholderPage';
import SettingsPage from './SettingsPage';
import ToolsPage from './ToolsPage';
import { storedParam, saveParam, ZLIB_DOMAINS } from './api';
import type { ZlibDomain } from './api';

type NavKey = 'home' | 'booklists' | 'history' | 'downloads' | 'profile' | 'settings' | 'tools';
type PaneKind = NavKey | 'book' | 'booklist';

interface Pane {
  key: string;
  page: PaneKind;
  arg?: string;
  from?: NavKey;
}

const NAV: Array<[NavKey, string]> = [
  ['home', '首页'],
  ['booklists', '书单'],
  ['history', '下载历史'],
  ['downloads', '下载列表'],
  ['profile', '个人信息'],
  ['settings', '设置'],
  ['tools', '工具'],
];

function tokenFromUrl(url: string): string {
  const part = url.split('/book/')[1];
  return part ? part.split('/')[0].split('?')[0] : '';
}

function navOf(pane: Pane | undefined): NavKey {
  if (!pane) return 'home';
  if (pane.page === 'book' || pane.page === 'booklist') return pane.from ?? 'home';
  return pane.page as NavKey;
}

export default function App() {
  const stored = storedParam('domain', ZLIB_DOMAINS[0]);
  const [domain, setDomain] = useState<ZlibDomain>(
    (ZLIB_DOMAINS as readonly string[]).includes(stored) ? (stored as ZlibDomain) : 'z-library.sk'
  );
  const [panes, setPanes] = useState<Pane[]>([{ key: 'home', page: 'home' }]);
  const [active, setActive] = useState('home');
  const [logged, setLogged] = useState(false);
  const [seed, setSeed] = useState({ query: '', nonce: 0 });

  const current = panes.find((pane) => pane.key === active) ?? panes[0];
  const activeNav = navOf(current);
  const isDetail = current.page === 'book' || current.page === 'booklist';

  const activate = (pane: Pane) => {
    setPanes((prev) => (prev.some((entry) => entry.key === pane.key) ? prev : [...prev, pane]));
    setActive(pane.key);
  };

  const go = (page: NavKey) => activate({ key: page, page });

  const openBook = (url: string) => {
    const token = tokenFromUrl(url);
    if (!token) return;
    activate({ key: `book:${token}`, page: 'book', arg: token, from: activeNav });
  };

  const openBooklist = (url: string) =>
    activate({ key: `booklist:${url}`, page: 'booklist', arg: url, from: activeNav });

  const searchAuthor = (name: string) => {
    const trimmed = name.trim();
    if (!trimmed) return;
    activate({ key: 'home', page: 'home' });
    setSeed((prev) => ({ query: `author:${trimmed}`, nonce: prev.nonce + 1 }));
  };

  const changeDomain = (next: ZlibDomain) => {
    setDomain(next);
    saveParam('domain', next);
  };

  const renderPane = (pane: Pane) => {
    switch (pane.page) {
      case 'home':
        return <HomePage domain={domain} logged={logged} seed={seed} onOpenBook={openBook} onAuthor={searchAuthor} />;
      case 'booklists':
        return (
          <BooklistsPage
            domain={domain}
            logged={logged}
            onOpenBook={openBook}
            onOpenBooklist={openBooklist}
            onAuthor={searchAuthor}
          />
        );
      case 'history':
        return <HistoryPage domain={domain} logged={logged} onOpenBook={openBook} />;
      case 'downloads':
        return <DownloadsPage logged={logged} active={pane.key === active} />;
      case 'profile':
        return <PlaceholderPage title="个人信息" />;
      case 'settings':
        return <SettingsPage />;
      case 'tools':
        return <ToolsPage domain={domain} />;
      case 'book':
        return (
          <BookDetailPage token={pane.arg ?? ''} domain={domain} logged={logged} onAuthor={searchAuthor} />
        );
      case 'booklist':
        return (
          <BooklistDetailPage
            listUrl={pane.arg ?? ''}
            domain={domain}
            logged={logged}
            onOpenBook={openBook}
            onAuthor={searchAuthor}
          />
        );
      default:
        return null;
    }
  };

  return (
    <div className="shell">
      <nav className="glass-panel side-nav">
        <h1>Ebook Toolbox</h1>
        {NAV.map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={activeNav === key ? 'nav-item active' : 'nav-item'}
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
          {isDetail ? (
            <div style={{ marginBottom: '0.7rem' }}>
              <button type="button" className="link" onClick={() => go(activeNav)}>
                ← 返回{NAV.find(([key]) => key === activeNav)?.[1] ?? '上一页'}
              </button>
            </div>
          ) : null}

          {panes.map((pane) => (
            <div key={pane.key} style={{ display: pane.key === active ? undefined : 'none' }}>
              {renderPane(pane)}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
