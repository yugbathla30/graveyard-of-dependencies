import { describe, it, expect } from 'vitest';
import { relativeTime, fmtVersion, fmtNum, fmtCompact, fmtPercent, classMeta, classify, confidenceLabel, fmtDate, repoHref } from '../format';

const NOW = Date.parse('2026-01-10T12:00:00Z');

describe('relativeTime', () => {
  it('handles null, undefined and invalid input', () => {
    expect(relativeTime(null, NOW)).toBe('—');
    expect(relativeTime(undefined, NOW)).toBe('—');
    expect(relativeTime('banana', NOW)).toBe('—');
    expect(relativeTime('', NOW)).toBe('—');
  });
  it('formats the past', () => {
    expect(relativeTime('2026-01-10T11:59:40Z', NOW)).toBe('just now');
    expect(relativeTime('2026-01-10T11:55:00Z', NOW)).toBe('5 minutes ago');
    expect(relativeTime('2026-01-10T11:00:00Z', NOW)).toBe('1 hour ago');
    expect(relativeTime('2026-01-07T12:00:00Z', NOW)).toBe('3 days ago');
    expect(relativeTime('2025-11-10T12:00:00Z', NOW)).toBe('2 months ago');
    expect(relativeTime('2024-01-10T12:00:00Z', NOW)).toBe('2 years ago');
  });
  it('formats the future', () => {
    expect(relativeTime('2026-01-10T14:00:00Z', NOW)).toBe('in 2 hours');
    expect(relativeTime('2026-01-11T12:00:00Z', NOW)).toBe('in 1 day');
    expect(relativeTime('2026-01-10T12:00:20Z', NOW)).toBe('just now');
  });
  it('accepts Date and number inputs', () => {
    expect(relativeTime(new Date('2026-01-10T11:00:00Z'), NOW)).toBe('1 hour ago');
  });
});

describe('fmtVersion', () => {
  it('shows a dash for missing values', () => {
    expect(fmtVersion(null)).toBe('—');
    expect(fmtVersion('')).toBe('—');
    expect(fmtVersion(undefined)).toBe('—');
  });
  it('strips a leading v and whitespace', () => {
    expect(fmtVersion(' v1.2.3 ')).toBe('1.2.3');
    expect(fmtVersion('2.0.0-rc.1')).toBe('2.0.0-rc.1');
  });
  it('truncates very long versions', () => {
    const out = fmtVersion('1.0.0-alpha.20260101.abcdef0123456789');
    expect(out.length).toBeLessThanOrEqual(20);
    expect(out.endsWith('…')).toBe(true);
  });
});

describe('numbers', () => {
  it('fmtNum groups thousands and dashes missing values', () => {
    expect(fmtNum(1234567)).toBe('1,234,567');
    expect(fmtNum(0)).toBe('0');
    expect(fmtNum(null)).toBe('—');
    expect(fmtNum(NaN)).toBe('—');
  });
  it('fmtCompact abbreviates', () => {
    expect(fmtCompact(999)).toBe('999');
    expect(fmtCompact(1234)).toBe('1.2k');
    expect(fmtCompact(15300)).toBe('15k');
    expect(fmtCompact(2500000)).toBe('2.5M');
    expect(fmtCompact(null)).toBe('—');
  });
  it('fmtPercent', () => {
    expect(fmtPercent(72)).toBe('72%');
    expect(fmtPercent(null)).toBe('—');
  });
  it('fmtDate is UTC and stable', () => {
    expect(fmtDate('2026-01-10T23:59:00Z')).toBe('10 Jan 2026');
    expect(fmtDate(null)).toBe('—');
  });
});

describe('classification mapping', () => {
  const cases: [string | null, string, string][] = [
    ['healthy', 'Healthy', '--c-healthy'],
    ['stable', 'Stable', '--c-stable'],
    ['at_risk', 'At risk', '--c-at-risk'],
    ['critical', 'Critical', '--c-critical'],
    ['dormant', 'Dormant', '--c-dormant'],
    ['insufficient_data', 'Insufficient data', '--c-unknown'],
    [null, 'Not scored', '--c-unknown'],
  ];
  it.each(cases)('maps %s', (key, label, token) => {
    const m = classMeta(key as any);
    expect(m.label).toBe(label);
    expect(m.color).toBe(`var(${token})`);
    expect(m.hint.length).toBeGreaterThan(5);
  });
  it('never uses the word abandoned', () => {
    for (const [k] of cases) expect(JSON.stringify(classMeta(k as any)).toLowerCase()).not.toContain('abandon');
  });
  it('classify follows the DVI bands', () => {
    expect(classify(100)).toBe('healthy');
    expect(classify(80)).toBe('healthy');
    expect(classify(79)).toBe('stable');
    expect(classify(60)).toBe('stable');
    expect(classify(59)).toBe('at_risk');
    expect(classify(40)).toBe('at_risk');
    expect(classify(39)).toBe('critical');
    expect(classify(20)).toBe('critical');
    expect(classify(19)).toBe('dormant');
    expect(classify(null)).toBeNull();
  });
  it('confidenceLabel', () => {
    expect(confidenceLabel(80)).toBe('high');
    expect(confidenceLabel(50)).toBe('medium');
    expect(confidenceLabel(10)).toBe('low');
    expect(confidenceLabel(null)).toBe('unknown');
  });
});

describe('repoHref', () => {
  it('builds GitHub links from shorthand and passes URLs through', () => {
    expect(repoHref('expressjs/express')).toBe('https://github.com/expressjs/express');
    expect(repoHref('https://github.com/a/b')).toBe('https://github.com/a/b');
    expect(repoHref('javascript:alert(1)')).toBeNull();
    expect(repoHref(null)).toBeNull();
  });
});
