import { describe, expect, it } from 'vitest';
import { render } from '@testing-library/preact';
import { ModelChangeNote } from '../ui';

describe('ModelChangeNote', () => {
  it('appears only when scores from different models are shown together', () => {
    const { container, rerender } = render(<ModelChangeNote versions={['dvi-1.1', undefined, 'dvi-1.1']} subject="your dependencies" />);
    expect(container).toBeEmptyDOMElement();
    rerender(<ModelChangeNote versions={['dvi-1.0', 'dvi-1.0', 'dvi-1.1']} subject="your dependencies" />);
    expect(container).toHaveTextContent('The scoring model changed during this period (dvi-1.0, dvi-1.1), so a jump may come from the formula and not from your dependencies.');
  });
});
