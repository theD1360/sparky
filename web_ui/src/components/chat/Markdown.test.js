/* eslint-disable testing-library/no-node-access, testing-library/no-container -- asserts rendered markdown structure (br, table, pre) that has no accessible query */
import React from 'react';
import { render } from '@testing-library/react';
import Markdown from './Markdown';

const html = (md) => render(<Markdown>{md}</Markdown>).container;

describe('Markdown', () => {
  test('single newlines become line breaks', () => {
    const c = html('12 Main St\nSpringfield, IL\n62701');
    expect(c.querySelectorAll('p')).toHaveLength(1);
    expect(c.querySelectorAll('p br')).toHaveLength(2);
  });

  test('a blank line still starts a new paragraph', () => {
    const c = html('one\n\ntwo');
    expect(c.querySelectorAll('p')).toHaveLength(2);
    expect(c.querySelectorAll('br')).toHaveLength(0);
  });

  test('GFM table renders inside the scroll wrapper', () => {
    const c = html('| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |');
    expect(c.querySelectorAll('.table-scroll table')).toHaveLength(1);
    expect(c.querySelectorAll('th')).toHaveLength(2);
    expect(c.querySelectorAll('td')).toHaveLength(4);
    expect(c.querySelectorAll('table br')).toHaveLength(0);
  });

  test('fenced code block keeps its lines without extra br', () => {
    const c = html('```python\nx = 1\ny = 2\nz = 3\n```');
    expect(c.querySelector('pre code').textContent).toBe('x = 1\ny = 2\nz = 3\n');
    expect(c.querySelectorAll('pre br')).toHaveLength(0);
  });

  test('bullet list keeps its structure', () => {
    const c = html('- one\n- two\n- three');
    expect(c.querySelectorAll('ul > li')).toHaveLength(3);
    expect(c.querySelectorAll('br')).toHaveLength(0);
  });
});
