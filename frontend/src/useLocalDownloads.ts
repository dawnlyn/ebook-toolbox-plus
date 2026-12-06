import { useCallback, useState } from 'react';
import { checkLocalDownloads } from './api';
import type { LocalCheckItem } from './api';

/**
 * 本机是否已有这本书：按「标题 (作者)」命名规则在下载目录里找文件，
 * 名字不符合规则的文件不算已下载。与顶栏的站点下载历史互不影响。
 */
export function useLocalDownloads() {
  const [keys, setKeys] = useState<Set<string>>(() => new Set<string>());

  const mark = useCallback(async (items: LocalCheckItem[]) => {
    const list = items.filter((item) => item.key && item.title);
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
