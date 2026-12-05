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
