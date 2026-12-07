export const API_BASE = 'http://127.0.0.1:8000';
export const WS_BASE = 'ws://127.0.0.1:8000';

export const ZLIB_DOMAINS = ['z-library.sk', 'z-lib.sk', '1lib.sk'] as const;
export type ZlibDomain = (typeof ZLIB_DOMAINS)[number];

export interface ZlibError {
  code: string;
  message: string;
  http_status: number;
}

export interface Book {
  id?: string | number;
  hash?: string;
  name?: string;
  title?: string;
  authors?: string[] | Record<string, string>[];
  author?: string;
  year?: string;
  language?: string;
  extension?: string;
  size?: string;
  cover?: string;
  url?: string;
  download_url?: string;
  date?: string;
  time?: string;
  description?: string;
  rating?: string;
  publisher?: string;
  count?: string;
  views?: string;
  [key: string]: unknown;
}

export interface ZlibEnvelope {
  ok: boolean;
  error?: ZlibError;
  domain?: string;
  transport?: string | null;
  used_browser?: boolean;
  waf_solved?: number;
  last_status?: number | null;
  items?: Book[];
  total?: number;
  page?: number;
  [key: string]: unknown;
}

export type Params = Record<string, string | number | boolean | undefined | null>;

export async function zlibRequest(
  path: string,
  params: Params = {},
  init: RequestInit = {}
): Promise<ZlibEnvelope> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') query.set(key, String(value));
  }
  const suffix = query.toString();
  const url = `${API_BASE}${path}${suffix ? `?${suffix}` : ''}`;

  const response = await fetch(url, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init.headers || {}) },
  });

  let payload: ZlibEnvelope;
  try {
    payload = (await response.json()) as ZlibEnvelope;
  } catch {
    payload = {
      ok: false,
      error: { code: 'bad_response', message: await response.text(), http_status: response.status },
    };
  }
  if (!response.ok && payload.ok !== false) {
    payload = {
      ok: false,
      error: { code: 'http_error', message: `HTTP ${response.status}`, http_status: response.status },
    };
  }
  return payload;
}

export function storedParam(key: string, fallback: string): string {
  const saved = localStorage.getItem(`param_zlib_${key}`);
  return saved !== null ? saved : fallback;
}

export function saveParam(key: string, value: string): void {
  localStorage.setItem(`param_zlib_${key}`, value);
}

export function authorNames(book: Book): string[] {
  const raw = book.authors ?? book.author;
  if (Array.isArray(raw)) {
    return raw.map((entry) => (typeof entry === 'string' ? entry : String(entry?.author ?? ''))).filter(Boolean);
  }
  if (typeof raw === 'string') return raw.split(/[;，、]/).map((part) => part.trim()).filter(Boolean);
  return [];
}

export function bookKey(book: Book): string {
  const href = String(book.url ?? '');
  if (href.includes('/book/')) return href.split('/book/')[1].split('/')[0];
  return String(book.id ?? href ?? '');
}

export function formatSize(extension?: string, size?: string): string {
  const parts = [extension, size].filter((value) => value && String(value).trim());
  return parts.join(' · ');
}

export type DownloadStatus = 'queued' | 'downloading' | 'done' | 'reused' | 'failed';

export interface DownloadRecord {
  id: number;
  name: string;
  link: string;
  path: string;
  domain: string;
  status: DownloadStatus;
  bytes_done: number;
  bytes_total: number;
  bytes_per_second?: number;
  error: string;
  created_at: string;
  finished_at: string;
}

export interface DownloadList extends ZlibEnvelope {
  records?: DownloadRecord[];
  running?: number;
  limit?: number;
  download_dir?: string;
}

export interface QueueItem {
  link: string;
  filename_hint?: string;
  authors?: string[];
  book_ref?: string;
  /** 站点的数字书号，入队时一并存进记录，后续取元数据不必再靠标题找书 */
  book_id?: string | number;
  /** 站点原样标题，不做文件名截断 */
  title?: string;
}

export async function queueDownloads(items: QueueItem[], domain: string, subdir = ''): Promise<ZlibEnvelope> {
  return zlibRequest('/api/zlib/download', {}, {
    method: 'POST',
    body: JSON.stringify({ items, domain, subdir }),
  });
}

export async function fetchDownloads(): Promise<DownloadList> {
  return (await zlibRequest('/api/zlib/downloads')) as DownloadList;
}

export async function clearDownloads(scope?: string): Promise<ZlibEnvelope> {
  return zlibRequest('/api/zlib/downloads/clear', {}, { method: 'POST', body: JSON.stringify(scope ? { scope } : {}) });
}

export async function retryDownloads(id?: number): Promise<ZlibEnvelope> {
  return zlibRequest('/api/zlib/downloads/retry', {}, { method: 'POST', body: JSON.stringify(id ? { id } : {}) });
}

export async function stopDownloads(id?: number): Promise<ZlibEnvelope> {
  return zlibRequest('/api/zlib/downloads/stop', {}, { method: 'POST', body: JSON.stringify(id ? { id } : {}) });
}

export async function fixDownloadNames(): Promise<ZlibEnvelope> {
  return zlibRequest('/api/zlib/downloads/fix-names', {}, { method: 'POST' });
}

export interface LocalCheckItem {
  key: string;
  /** 站点数字书号，对上了就算本机已有 */
  id?: string | number;
  /** /book/<token> 地址，记录里没有数字书号时比它 */
  ref?: string;
}

/** 后端按下载记录里的书号判定本机是否已有这本书，返回命中项的 key。 */
export async function checkLocalDownloads(items: LocalCheckItem[]): Promise<string[]> {
  if (!items.length) return [];
  const payload = await zlibRequest('/api/zlib/local-downloads', {}, { method: 'POST', body: JSON.stringify({ items }) });
  if (!payload.ok) return [];
  return (payload.keys as string[]) ?? [];
}

export const STATUS_LABELS: Record<DownloadStatus, string> = {
  queued: '排队中',
  downloading: '下载中',
  done: '已完成',
  reused: '已存在',
  failed: '失败',
};

export function progressPercent(record: DownloadRecord): number {
  if (record.status === 'done' || record.status === 'reused') return 100;
  if (!record.bytes_total) return 0;
  return Math.min(100, Math.round((record.bytes_done / record.bytes_total) * 100));
}

export function formatBytes(value: number): string {
  const units = ['B', 'KB', 'MB', 'GB'];
  let size = value;
  let index = 0;
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return `${index === 0 ? size : size.toFixed(1)} ${units[index]}`;
}

export function formatStamp(raw: string): string {
  if (!raw) return '—';
  return raw.replace('T', ' ');
}

export function formatSpeed(record: DownloadRecord): string {
  if (record.status !== 'downloading') return '—';
  const rate = Number(record.bytes_per_second ?? 0);
  return rate > 0 ? `${formatBytes(rate)}/s` : '—';
}
