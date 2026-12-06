import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchLocalDownloads } from './api';

/** 本机下载记录里已下完且文件仍在磁盘上的书籍 token，与站点下载历史互不影响。 */
export function useLocalDownloads() {
  const [tokens, setTokens] = useState<Set<string>>(() => new Set<string>());
  const started = useRef<boolean>(false);

  const reload = useCallback(async () => {
    try {
      setTokens(new Set(await fetchLocalDownloads()));
    } catch {
      // 读取失败时保留上一次结果，不把它冲成空集
    }
  }, []);

  useEffect(() => {
    if (started.current) return undefined;
    started.current = true;
    let alive = true;
    // 推迟到微任务，避免在 effect 同步阶段改状态造成级联渲染
    queueMicrotask(() => {
      if (alive) void reload();
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reload]);

  return { tokens, reload };
}
