import { describe, it, expect, vi } from 'vitest';
import { renderHook } from '@testing-library/preact';
import { nextPollDelay, isTerminalScan, usePolling } from '../hooks';

describe('poll helpers', () => {
  it('uses 1s for the first 30s and 3s afterwards', () => {
    expect(nextPollDelay(0)).toBe(1000);
    expect(nextPollDelay(29_999)).toBe(1000);
    expect(nextPollDelay(30_000)).toBe(3000);
    expect(nextPollDelay(120_000)).toBe(3000);
  });
  it('knows terminal scan states', () => {
    for (const s of ['completed', 'partially_completed', 'failed']) expect(isTerminalScan(s)).toBe(true);
    for (const s of ['queued', 'running']) expect(isTerminalScan(s)).toBe(false);
  });
});

describe('usePolling', () => {
  it('stops after a terminal result', async () => {
    vi.useFakeTimers();
    const results = [{ status: 'running' }, { status: 'running' }, { status: 'completed' }];
    const fetcher = vi.fn(async () => results[Math.min(fetcher.mock.calls.length - 1, 2)]);
    const { result } = renderHook(() => usePolling(fetcher, (d) => isTerminalScan(d.status)));
    await vi.advanceTimersByTimeAsync(10_000);
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(result.current.data?.status).toBe('completed');
    await vi.advanceTimersByTimeAsync(10_000);
    expect(fetcher).toHaveBeenCalledTimes(3);
  });

  it('backs off from 1s to 3s after 30s', async () => {
    vi.useFakeTimers();
    const fetcher = vi.fn(async () => ({ status: 'running' }));
    renderHook(() => usePolling(fetcher, (d) => isTerminalScan(d.status)));
    await vi.advanceTimersByTimeAsync(30_000);
    const before = fetcher.mock.calls.length;
    expect(before).toBeGreaterThanOrEqual(29);
    await vi.advanceTimersByTimeAsync(6_000);
    expect(fetcher.mock.calls.length - before).toBe(2);
  });

  it('stops polling on unmount', async () => {
    vi.useFakeTimers();
    const fetcher = vi.fn(async () => ({ status: 'running' }));
    const { unmount } = renderHook(() => usePolling(fetcher, () => false));
    await vi.advanceTimersByTimeAsync(2500);
    const n = fetcher.mock.calls.length;
    unmount();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(fetcher.mock.calls.length).toBe(n);
  });

  it('surfaces errors and gives up after repeated failures', async () => {
    vi.useFakeTimers();
    const fetcher = vi.fn(async () => { throw new Error('boom'); });
    const { result } = renderHook(() => usePolling(fetcher, () => false));
    await vi.advanceTimersByTimeAsync(60_000);
    expect(result.current.error).toBeTruthy();
    expect(fetcher.mock.calls.length).toBeLessThanOrEqual(6);
  });
});
