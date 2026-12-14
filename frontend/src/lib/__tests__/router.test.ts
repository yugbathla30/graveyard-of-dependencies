import { describe, it, expect } from 'vitest';
import { renderHook, act } from '@testing-library/preact';
import { matchPath, parseQuery, stringifyQuery, navigate, useLocation, setQuery } from '../router';

describe('matchPath', () => {
  it('matches static paths', () => {
    expect(matchPath('/projects', '/projects')).toEqual({});
    expect(matchPath('/', '/')).toEqual({});
  });
  it('extracts params', () => {
    expect(matchPath('/projects/:id', '/projects/42')).toEqual({ id: '42' });
    expect(matchPath('/a/:x/b/:y', '/a/1/b/two')).toEqual({ x: '1', y: 'two' });
  });
  it('decodes params and ignores a trailing slash', () => {
    expect(matchPath('/packages/:id', '/packages/a%20b/')).toEqual({ id: 'a b' });
  });
  it('returns null on mismatch', () => {
    expect(matchPath('/projects/:id', '/projects')).toBeNull();
    expect(matchPath('/projects/:id', '/projects/1/2')).toBeNull();
    expect(matchPath('/projects', '/packages')).toBeNull();
  });
});

describe('query string', () => {
  it('parses with and without leading ?', () => {
    expect(parseQuery('?a=1&b=x%20y')).toEqual({ a: '1', b: 'x y' });
    expect(parseQuery('a=1')).toEqual({ a: '1' });
    expect(parseQuery('')).toEqual({});
  });
  it('keeps keys without values as empty strings', () => {
    expect(parseQuery('?flag')).toEqual({ flag: '' });
  });
  it('serialises, skipping empty values, and encodes', () => {
    expect(stringifyQuery({ q: 'a b', page: 2, empty: '', none: null, undef: undefined, f: false })).toBe('?q=a%20b&page=2&f=false');
    expect(stringifyQuery({})).toBe('');
  });
  it('round-trips', () => {
    const q = { q: 'x&y=z', sort: '-dvi' };
    expect(parseQuery(stringifyQuery(q))).toEqual(q);
  });
});

describe('navigation', () => {
  it('navigate updates location and useLocation', () => {
    const { result } = renderHook(() => useLocation());
    expect(result.current.path).toBe('/');
    act(() => navigate('/projects/3?tab=graph'));
    expect(window.location.pathname).toBe('/projects/3');
    expect(result.current.path).toBe('/projects/3');
    expect(result.current.query).toEqual({ tab: 'graph' });
  });
  it('replace does not add history entries', () => {
    const before = window.history.length;
    act(() => navigate('/x', { replace: true }));
    expect(window.history.length).toBe(before);
  });
  it('setQuery merges a patch, drops empty values and resets nothing else', () => {
    act(() => navigate('/projects/1?tab=deps&q=a&page=3'));
    act(() => setQuery({ q: 'b', page: '' }));
    expect(window.location.pathname).toBe('/projects/1');
    expect(parseQuery(window.location.search)).toEqual({ tab: 'deps', q: 'b' });
  });
  it('reacts to popstate', () => {
    const { result } = renderHook(() => useLocation());
    act(() => {
      window.history.pushState(null, '', '/graveyard?sort=name');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    expect(result.current.path).toBe('/graveyard');
    expect(result.current.query.sort).toBe('name');
  });
});
