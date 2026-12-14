// API token storage. localStorage may be unavailable (private mode, blocked), so every access is guarded.
const KEY = 'gd.api_token';
let memory: string | null = null;
const listeners = new Set<() => void>();
const authListeners = new Set<() => void>();

export function getToken(): string | null {
  if (memory) return memory;
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function setToken(token: string | null): void {
  memory = token || null;
  try {
    if (token) localStorage.setItem(KEY, token);
    else localStorage.removeItem(KEY);
  } catch {
    /* keep the in-memory copy */
  }
  authListeners.forEach((l) => l());
}

/** Subscribe to "the API said 401". Returns an unsubscribe function. */
export function onUnauthorized(cb: () => void): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}
export function emitUnauthorized(): void {
  listeners.forEach((l) => l());
}
/** Subscribe to token changes. */
export function onTokenChange(cb: () => void): () => void {
  authListeners.add(cb);
  return () => authListeners.delete(cb);
}
