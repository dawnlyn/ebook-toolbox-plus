export const API_BASE = 'http://127.0.0.1:8000';
export const WS_BASE = 'ws://127.0.0.1:8000';

export const ZLIB_DOMAINS = ['z-library.sk', 'z-lib.sk', '1lib.sk'] as const;

export interface ZlibError {
  code: string;
  message: string;
  http_status: number;
}

export interface ZlibEnvelope {
  ok: boolean;
  error?: ZlibError;
  domain?: string;
  transport?: string | null;
  used_browser?: boolean;
  waf_solved?: number;
  last_status?: number | null;
  [key: string]: unknown;
}

export async function zlibRequest(
  path: string,
  params: Record<string, string | number | boolean | undefined> = {},
  init: RequestInit = {}
): Promise<ZlibEnvelope> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') query.set(key, String(value));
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
    payload = { ok: false, error: { code: 'bad_response', message: await response.text(), http_status: response.status } };
  }
  if (!response.ok && payload.ok !== false) {
    payload = { ok: false, error: { code: 'http_error', message: `HTTP ${response.status}`, http_status: response.status } };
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
