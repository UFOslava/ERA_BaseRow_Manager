import { describe, it, expect } from 'vitest';
import {
  valueText, normalizeText, itemMatchesQuery, matchedFields,
  isDirectPnOrSearchHelperMatch, matchRanges, highlightText,
} from '../src/explorer/search.js';

const item = {
  id: 128,
  'Part Number': '40-00057',
  'Full PN': '40-00057 Rev.A',
  'Item description': 'R1, R2, R3, R4 CRGCQ1206F39R',
  'External PN': 'Resistor 39R 1%',
  Manufacturer: [{ id: 19, value: 'TE Connectivity' }],
  Notes: 'Use 10µF bypass',
};

describe('search: values and normalization', () => {
  it('reads Baserow link rows and select objects', () => {
    expect(valueText([{ value: 'A' }, { value: 'B' }])).toBe('A B');
    expect(valueText({ id: 1, value: 'C' })).toBe('C');
    expect(valueText(null)).toBe('');
  });
  it('folds micro and ohm signs', () => {
    expect(normalizeText('10µF')).toBe('10uf');
    expect(normalizeText('10kΩ')).toBe('10kohm');
  });
});

describe('search: itemMatchesQuery', () => {
  it('finds infix, manufacturer and notes hits', () => {
    expect(itemMatchesQuery(item, '1206')).toBe(true);
    expect(itemMatchesQuery(item, 'te connectivity')).toBe(true);
    expect(itemMatchesQuery(item, '10uf')).toBe(true);
    expect(itemMatchesQuery(item, '10μf')).toBe(true);
  });
  it('ignores dividers in part numbers', () => {
    expect(itemMatchesQuery(item, '4000057')).toBe(true);
    expect(itemMatchesQuery(item, '40-00057 rev.a')).toBe(true);
  });
  it('ALL vs ANY', () => {
    expect(itemMatchesQuery(item, 'capacitor 1206')).toBe(false);
    expect(itemMatchesQuery(item, 'capacitor 1206', 'any')).toBe(true);
  });
  it('does not crash on odd field types', () => {
    expect(itemMatchesQuery({ id: 1, revision: { value: 'B' }, notes: null }, 'b')).toBe(true);
    expect(itemMatchesQuery({ id: 2, 'Search helper': ['x', 'y'] }, 'y')).toBe(true);
  });
  it('reports which field matched', () => {
    expect(matchedFields(item, 'connectivity').map(f => f.key)).toEqual(['manufacturer']);
  });
  it('exact PN hits are direct matches', () => {
    expect(isDirectPnOrSearchHelperMatch(item, '4000057')).toBe(true);
    expect(isDirectPnOrSearchHelperMatch(item, '40-000')).toBe(false);
  });
});

describe('search: highlighting', () => {
  it('marks every token, case-insensitively', () => {
    expect(highlightText('Generic Resistor 10k', 'resistor 10k')).toBe('Generic <mark>Resistor</mark> <mark>10k</mark>');
  });
  it('marks divider-less PN queries across dividers', () => {
    expect(highlightText('40-00057', '4000057')).toBe('<mark>40-00057</mark>');
    expect(matchRanges('PN 40-00057 x', '4000057')).toEqual([[3, 11]]);
  });
  it('maps folded characters back to the source text', () => {
    expect(highlightText('10µF cap', '10uf')).toBe('<mark>10µF</mark> cap');
  });
  it('escapes HTML and never marks inside entities', () => {
    expect(highlightText('<b>&amp</b>', 'amp')).toBe('&lt;b&gt;&amp;<mark>amp</mark>&lt;/b&gt;');
    expect(highlightText('a < b', '')).toBe('a &lt; b');
  });
  it('merges overlapping hits', () => {
    expect(highlightText('abcdef', 'abc cde')).toBe('<mark>abcde</mark>f');
  });
});
