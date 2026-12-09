import { describe, it, expect } from 'vitest';
import { canonicalStateName, lookupByState, ENGINEERING_USE, LEGACY_ENGINEERING_USE } from '../src/states.js';

describe('lifecycle state names', () => {
  it('shows the misspelled stored value as Engineering Use', () => {
    expect(canonicalStateName(LEGACY_ENGINEERING_USE)).toBe(ENGINEERING_USE);
    expect(canonicalStateName('engineerig use')).toBe(ENGINEERING_USE);
    expect(canonicalStateName('Production Use')).toBe('Production Use');
    expect(canonicalStateName(undefined)).toBeUndefined();
  });

  it('finds a colour under either spelling', () => {
    expect(lookupByState({ 'Engineerig Use': 'blue' }, 'Engineering Use')).toBe('blue');
    expect(lookupByState({ 'Engineering Use': 'blue' }, 'Engineerig Use')).toBe('blue');
    expect(lookupByState({ EOL: 'brown' }, 'EOL')).toBe('brown');
    expect(lookupByState({ EOL: 'brown' }, 'Unknown')).toBeUndefined();
  });
});
