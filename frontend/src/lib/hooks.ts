import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { ApiError } from '../api/client';

export const isTerminalScan = (status: string): boolean => status === 'completed' || status === 'partially_completed' || status === 'failed';

/** 1 s for the first 30 s, then 3 s. */
export function nextPollDelay(elapsedMs: number): number {
  return elapsedMs >= 30_000 ? 3000 : 1000;
}

export function usePolling<T>(fetcher: () => Promise<T>, isDone: (d: T) => boolean): { data: T | null; error: Error | null } {
  const [state, setState] = useState<{ data: T | null; error: Error | null }>({ data: null, error: null });
  const fetchRef = useRef(fetcher);
  const doneRef = useRef(isDone);
  fetchRef.current = fetcher;
  doneRef.current = isDone;
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;
    const started = Date.now();
    const tick = async () => {
      try {
        const d = await fetchRef.current();
        if (stopped) return;
        failures = 0;
        setState({ data: d, error: null });
        if (doneRef.current(d)) return;
      } catch (e) {
        if (stopped) return;
        failures++;
        setState((s) => ({ data: s.data, error: e as Error }));
        const status = e instanceof ApiError ? e.status : 0;
        if (failures >= 5 || status === 404 || status === 401) return;
      }
      timer = setTimeout(tick, nextPollDelay(Date.now() - started));
    };
    tick();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, []);
  return state;
}

export interface ApiState<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  reload: () => void;
}

/** Fetch on mount and whenever deps change. Keeps the previous data while reloading. */
export function useApi<T>(fn: (signal: AbortSignal) => Promise<T>, deps: unknown[]): ApiState<T> {
  const [state, setState] = useState<{ data: T | null; error: ApiError | null; loading: boolean }>({ data: null, error: null, loading: true });
  const [nonce, setNonce] = useState(0);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  useEffect(() => {
    const ctl = new AbortController();
    setState((s) => ({ ...s, loading: true }));
    fnRef
      .current(ctl.signal)
      .then((data) => !ctl.signal.aborted && setState({ data, error: null, loading: false }))
      .catch((e) => {
        if (ctl.signal.aborted || (e as Error)?.name === 'AbortError') return;
        setState((s) => ({ data: s.data, error: e instanceof ApiError ? e : new ApiError(0, String(e?.message ?? e)), loading: false }));
      });
    return () => ctl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce]);
  const reload = useCallback(() => setNonce((n) => n + 1), []);
  return { ...state, reload };
}

export function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export function useTitle(title: string): void {
  useEffect(() => {
    document.title = title ? `${title} · Graveyard of Dependencies` : 'Graveyard of Dependencies';
  }, [title]);
}

/** Calls fn every ms while mounted. */
export function useInterval(fn: () => void, ms: number): void {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    const t = setInterval(() => ref.current(), ms);
    return () => clearInterval(t);
  }, [ms]);
}
