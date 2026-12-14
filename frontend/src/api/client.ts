import { emitUnauthorized, getToken } from './auth';

export const API_BASE: string = (import.meta.env?.VITE_API_BASE as string | undefined) ?? '/api/v1';

export class ApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

type QueryValue = string | number | boolean | null | undefined;
export interface RequestOptions {
  query?: Record<string, QueryValue>;
  signal?: AbortSignal;
}

function qs(query?: Record<string, QueryValue>): string {
  if (!query) return '';
  const p: string[] = [];
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === '') continue;
    p.push(`${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
  }
  return p.length ? `?${p.join('&')}` : '';
}

function detailOf(body: unknown, fallback: string): string {
  const d = (body as { detail?: unknown } | null)?.detail;
  if (typeof d === 'string' && d) return d;
  if (Array.isArray(d)) {
    const msgs = d.map((x) => (typeof x === 'string' ? x : (x as { msg?: string })?.msg)).filter(Boolean);
    if (msgs.length) return msgs.join('; ');
  }
  return fallback;
}

async function parseError(res: Response): Promise<ApiError> {
  const fallback = `Request failed (${res.status}${res.statusText ? ' ' + res.statusText : ''})`;
  let body: unknown = null;
  try {
    if ((res.headers.get('content-type') ?? '').includes('json')) body = await res.json();
  } catch {
    /* not JSON */
  }
  return new ApiError(res.status, detailOf(body, fallback));
}

async function send(method: string, path: string, opts: RequestOptions & { json?: unknown; form?: FormData } = {}): Promise<Response> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.json !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(opts.json);
  }
  let res: Response;
  try {
    res = await fetch(API_BASE + path + qs(opts.query), { method, headers, body, signal: opts.signal });
  } catch (e) {
    if ((e as Error)?.name === 'AbortError') throw e;
    throw new ApiError(0, 'Could not reach the API. Check that the backend is running.');
  }
  if (!res.ok) {
    const err = await parseError(res);
    if (res.status === 401) emitUnauthorized();
    throw err;
  }
  return res;
}

async function json<T>(res: Response): Promise<T> {
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  get: async <T>(path: string, opts?: RequestOptions): Promise<T> => json<T>(await send('GET', path, opts)),
  post: async <T>(path: string, body?: unknown, opts?: RequestOptions): Promise<T> =>
    json<T>(await send('POST', path, { ...opts, json: body === undefined ? undefined : body })),
  del: async <T = void>(path: string, opts?: RequestOptions): Promise<T> => json<T>(await send('DELETE', path, opts)),
  upload: async <T>(path: string, files: File[], fields: Record<string, string | undefined> = {}): Promise<T> => {
    const form = new FormData();
    for (const f of files) form.append('files', f, f.name);
    for (const [k, v] of Object.entries(fields)) if (v) form.append(k, v);
    return json<T>(await send('POST', path, { form }));
  },
  /** Authenticated download (the token cannot ride on a plain link). */
  download: async (path: string, filename: string, opts?: RequestOptions): Promise<void> => {
    const res = await send('GET', path, opts);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  },
};
