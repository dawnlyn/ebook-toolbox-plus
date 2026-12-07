import { useCallback, useState } from 'react';
import { checkLocalDownloads } from './api';
import type { LocalCheckItem } from './api';

/**
 * 本机是否已有这本书：以下载记录里的站点书号为准，id 对上且文件还在盘上就算已下载。
 * 记录删掉即视为没下载过，可以重新下载。与顶栏的站点下载历史互不影响。
 */
export function useLocalDownloads() {
  const [keys, setKeys] = useState<Set<string>>(() => new Set<string>());

  const mark = useCallback(async (items: LocalCheckItem[]) => {
    const list = items.filter((item) => item.key && (item.id || item.ref));
    if (!list.length) return;
    const found = await checkLocalDownloads(list);
    setKeys((prev) => {
      const next = new Set(prev);
      list.forEach((item) => next.delete(item.key));
      found.forEach((key) => next.add(key));
      return next;
    });
  }, []);

  return { keys, mark };
}
