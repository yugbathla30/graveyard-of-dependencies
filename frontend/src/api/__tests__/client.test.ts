import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api, ApiError, API_BASE } from '../client';
import { setToken, getToken, onUnauthorized } from '../auth';

function mockFetch(res: { status?: number; statusText?: string; headers?: Record<string, string>; jsonBody?: unknown; textBody?: string }) {
  const fn = vi.fn(async () => {
    const status = res.status ?? 200;
    return {
      ok: status >= 200 && status < 300,
      status,
      statusText: res.statusText ?? '',
      headers: new Headers(res.headers ?? { 'content-type': 'application/json' }),
      json: async () => {
        if (res.jsonBody === undefined) throw new Error('no json');
        return res.jsonBody;
      },
      text: async () => res.textBody ?? JSON.stringify(res.jsonBody ?? ''),
      blob: async () => new Blob([res.textBody ?? '']),
    } as unknown as Response;
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

describe('api client', () => {
  beforeEach(() => setToken(null));

  it('uses the /api/v1 base and serialises query params, dropping empty values', async () => {
    const f = mockFetch({ jsonBody: { items: [] } });
    await api.get('/projects/3/dependencies', { query: { q: 'react', page: 2, direct: false, ecosystem: '', sort: undefined, x: null } });
    const [url] = f.mock.calls[0] as unknown as [string];
    expect(API_BASE).toBe('/api/v1');
    expect(url).toBe('/api/v1/projects/3/dependencies?q=react&page=2&direct=false');
  });

  it('sends no Authorization header without a token and a Bearer header with one', async () => {
    const f = mockFetch({ jsonBody: {} });
    await api.get('/health');
    expect(((f.mock.calls[0] as any)[1].headers as Record<string, string>).Authorization).toBeUndefined();
    setToken('s3cret');
    await api.get('/health');
    expect(((f.mock.calls[1] as any)[1].headers as Record<string, string>).Authorization).toBe('Bearer s3cret');
  });

  it('stores the token and survives a throwing localStorage', () => {
    setToken('abc');
    expect(getToken()).toBe('abc');
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('denied');
    });
    expect(() => setToken('def')).not.toThrow();
    expect(getToken()).toBe('def');
    spy.mockRestore();
  });

  it('posts JSON with a content-type', async () => {
    const f = mockFetch({ status: 202, jsonBody: { scan_id: 1 } });
    const out = await api.post<{ scan_id: number }>('/projects/scan', { repo_url: 'a/b' });
    const init = (f.mock.calls[0] as any)[1];
    expect(init.method).toBe('POST');
    expect(init.headers['Content-Type']).toBe('application/json');
    expect(init.body).toBe(JSON.stringify({ repo_url: 'a/b' }));
    expect(out.scan_id).toBe(1);
  });

  it('turns JSON errors into a typed ApiError with status and detail', async () => {
    mockFetch({ status: 400, jsonBody: { detail: 'Not a GitHub repository URL' } });
    const err: any = await api.post('/projects/scan', {}).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(400);
    expect(err.detail).toBe('Not a GitHub repository URL');
    expect(err.message).toBe('Not a GitHub repository URL');
  });

  it('flattens FastAPI validation arrays into one message', async () => {
    mockFetch({ status: 422, jsonBody: { detail: [{ loc: ['body', 'repo_url'], msg: 'field required' }] } });
    const err: any = await api.post('/projects/scan', {}).catch((e) => e);
    expect(err.status).toBe(422);
    expect(err.detail).toContain('field required');
  });

  it('falls back to a status message when the error body is not JSON', async () => {
    mockFetch({ status: 502, statusText: 'Bad Gateway', headers: { 'content-type': 'text/html' }, textBody: '<html>' });
    const err: any = await api.get('/overview').catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(502);
    expect(err.detail).toMatch(/502|Bad Gateway/);
  });

  it('notifies listeners on 401 and still throws', async () => {
    mockFetch({ status: 401, jsonBody: { detail: 'Invalid token' } });
    const cb = vi.fn();
    const off = onUnauthorized(cb);
    const err: any = await api.get('/projects').catch((e) => e);
    expect(err.status).toBe(401);
    expect(cb).toHaveBeenCalledTimes(1);
    off();
    await api.get('/projects').catch(() => {});
    expect(cb).toHaveBeenCalledTimes(1);
  });

  it('returns undefined for 204', async () => {
    mockFetch({ status: 204, headers: {} });
    await expect(api.del('/projects/1')).resolves.toBeUndefined();
  });

  it('uploads multipart as FormData without forcing a content-type', async () => {
    const f = mockFetch({ status: 202, jsonBody: { scan_id: 9, project_id: 2, status: 'queued' } });
    const file = new File(['{}'], 'package.json', { type: 'application/json' });
    await api.upload('/projects/scan', [file], { name: 'mine' });
    const init = (f.mock.calls[0] as any)[1];
    expect(init.body).toBeInstanceOf(FormData);
    expect((init.body as FormData).getAll('files')).toHaveLength(1);
    expect((init.body as FormData).get('name')).toBe('mine');
    expect(init.headers['Content-Type']).toBeUndefined();
  });

  it('reports network failures as status 0', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
    const err: any = await api.get('/health').catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(0);
    expect(err.detail).toMatch(/reach the API/i);
  });
});
