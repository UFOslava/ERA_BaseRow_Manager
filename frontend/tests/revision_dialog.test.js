import { describe, it, expect } from 'vitest';
import { evaluate, violation } from '../src/revision-dialog.js';

const qn = (prefix, state, ids) => ({
  item: { category_prefix: prefix, lifecycle_state: state },
  enforcement: 'released_only',
  questions: ids.map(id => ({ id }))
});
const Q = ['q1', 'q2', 'q3', 'q4', 'q5', 'q6', 'q7'];
const no = ids => Object.fromEntries(ids.map(id => [id, 'no']));

describe('revision assessment evaluate() mirrors qi_rules', () => {
  it('green, amber and red on a released item', () => {
    const released = qn('30', 'Released', Q);
    expect(evaluate(released, no(Q)).result).toBe('green');
    const amber = evaluate(released, { ...no(Q), q7: 'yes' });
    expect(amber.result).toBe('amber');
    expect(violation(amber, 'Use up')).toBeTruthy();
    expect(violation(amber, 'Scrap')).toBeNull();
    const red = evaluate(released, { ...no(Q), q4: 'not_sure' });
    expect(red.result).toBe('red');
    expect(violation(red, 'Scrap')).toBeTruthy();
  });

  it('a COTS MPN change is red; software has no questions', () => {
    const cots = qn('40', 'Released', ['mpn', ...Q]);
    expect(evaluate(cots, { ...no(['mpn', ...Q]), mpn: 'yes' }).result).toBe('red');
    expect(evaluate(qn('60', 'Development', []), {}).result).toBe('software');
  });

  it('red on a development item is advisory unless both revisions stay in use', () => {
    const dev = qn('30', 'Development', [...Q, 'coexist']);
    const answers = { ...no(Q), q3: 'yes' };
    expect(evaluate(dev, answers).missing).toEqual(['coexist']);
    const advisory = evaluate(dev, { ...answers, coexist: 'no' });
    expect(advisory.binding).toBe(false);
    expect(violation(advisory, 'Use up')).toBeNull();
    expect(evaluate(dev, { ...answers, coexist: 'yes' }).binding).toBe(true);
  });
});
