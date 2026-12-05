import { useCallback, useEffect, useRef, useState } from 'react';
import { bookKey, zlibRequest } from './api';
import type { ZlibDomain } from './api';

const PAGE_SIZE = 50;
const MAX_PAGES = 3;

/** Book tokens present in the recent download history, used to badge cover tiles. */
export function useDownloadedTokens(domain: ZlibDomain, logged: boolean) {
  const [tokens, setTokens] = useState<Set<string>>(() => new Set<string>());
  const started = useRef<string | null>(null);

  const reload = useCallback(async () => {
    const found = new Set<string>();
    for (let page = 1; page <= MAX_PAGES; page += 1) {
      const payload = await zlibRequest('/api/zlib/history', { page, domain });
      if (!payload.ok) break;
      const items = payload.items ?? [];
      items.forEach((book) => {
        const key = bookKey(book);
        if (key) found.add(key);
      });
      if (items.length < PAGE_SIZE) break;
    }
    setTokens(found);
  }, [domain]);

  useEffect(() => {
    if (!logged) return undefined;
    if (started.current === domain) return undefined;
    started.current = domain;
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) void reload();
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [logged, domain]);

  return { tokens, reload };
}
