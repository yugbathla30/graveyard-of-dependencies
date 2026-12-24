import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/preact';
import { withUnits } from '../px';

describe('numeric inline styles', () => {
  it('get a px unit when rendered', () => {
    render(<div data-testid="a" style={{ display: 'flex', gap: 24, marginTop: 12, maxWidth: '70ch', opacity: 0.5, flexGrow: 3 }} />);
    const s = screen.getByTestId('a').style;
    expect([s.gap, s.marginTop, s.maxWidth, s.opacity, s.flexGrow]).toEqual(['24px', '12px', '70ch', '0.5', '3']);
  });

  it('keeps unitless properties, zero, negative lengths, custom properties and the original object', () => {
    const style = { fontWeight: 600, lineHeight: 1.4, zIndex: 2, padding: 0, marginLeft: -8, '--n': 3, color: 'red' };
    expect(withUnits(style)).toEqual({ ...style, marginLeft: '-8px' });
    expect(style.marginLeft).toBe(-8);
    const plain = { color: 'red', opacity: 1 };
    expect(withUnits(plain)).toBe(plain);
  });

  it('leaves string styles alone', () => {
    render(<div data-testid="b" style="gap: 3px" />);
    expect(screen.getByTestId('b').style.gap).toBe('3px');
  });
});
