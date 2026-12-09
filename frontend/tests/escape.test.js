import { describe, it, expect } from 'vitest';
import { escapeHtml } from '../src/escape.js';

describe('escapeHtml', () => {
  it('turns markup characters into text', () => {
    expect(escapeHtml('<img src=x onerror="alert(1)">')).toBe('&lt;img src=x onerror=&quot;alert(1)&quot;&gt;');
  });

  it('escapes ampersands first, so existing entities show literally', () => {
    expect(escapeHtml('R&D &lt;5 mm')).toBe('R&amp;D &amp;lt;5 mm');
  });

  it("escapes single quotes for attribute values", () => {
    expect(escapeHtml("Kapton 'tape'")).toBe('Kapton &#039;tape&#039;');
  });

  it('returns an empty string for null and undefined, and stringifies numbers', () => {
    expect(escapeHtml(null)).toBe('');
    expect(escapeHtml(undefined)).toBe('');
    expect(escapeHtml(0)).toBe('0');
  });

  it('renders as the original text when inserted with innerHTML', () => {
    const div = document.createElement('div');
    const text = 'Spacer <5 mm & "M3" <script>alert(1)</script>';
    div.innerHTML = `<span>${escapeHtml(text)}</span>`;
    expect(div.textContent).toBe(text);
    expect(div.querySelector('script')).toBeNull();
  });
});
