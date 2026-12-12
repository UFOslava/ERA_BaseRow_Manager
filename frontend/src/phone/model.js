// Phone layout: plain data helpers (no DOM), unit-tested.
import { valueText } from '../explorer/search.js';
import { canonicalStateName } from '../states.js';

// When the phone layout is on: touch screens narrower than 1024 px, and any window narrower
// than 600 px (Slava, 12 Dec 2026). An opened Galaxy Fold (600-1000 px, touch) gets it too.
export const PHONE_MEDIA_QUERY = '(max-width: 599px), (pointer: coarse) and (max-width: 1023px)';

// Hidden from the phone list unless the filter turns them on.
export const DEFAULT_HIDDEN_STATES = ['EOL', 'Do Not Use (Discard)'];

function stateText(v) {
  if (Array.isArray(v)) return stateText(v[0]);
  return canonicalStateName(valueText(v)) || '';
}

// One list row from any item shape the API returns: top-level nodes (snake_case)
// or flat/search rows (Baserow field names).
export function normalizeItem(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const pn = valueText(raw.part_number ?? raw['Part Number']).trim();
  const rev = valueText(raw.revision ?? raw.Revision).trim();
  const fullPn = valueText(raw.full_pn ?? raw['Full PN']).trim() || (rev ? `${pn} Rev.${rev}` : pn);
  return {
    id: raw.id,
    pn,
    rev,
    fullPn,
    desc: valueText(raw.description ?? raw['Item description'] ?? raw.Description).trim(),
    state: stateText(raw.state ?? raw.State),
    tbd: raw.tbd || null,
    oldRev: Array.isArray(raw.old_rev) ? raw.old_rev : [],
    category: pn.slice(0, 2),
  };
}

export function filterItems(items, { hiddenStates = DEFAULT_HIDDEN_STATES, categories = null } = {}) {
  const hidden = new Set(hiddenStates);
  return items.filter(i => i && !hidden.has(i.state) && (!categories || categories.size === 0 || categories.has(i.category)));
}

// Label/value facts for the drawer, from the full item record (GET /api/bom/items/<id>).
export function itemFacts(item) {
  if (!item) return [];
  const price = parseFloat(item['Price per unit']);
  const facts = [
    ['State', stateText(item.State)],
    ['Manufacturer', valueText(item.Manufacturer)],
    ['MPN', valueText(item['External Part Number'] ?? item['External PN'])],
    ['Sourced by', valueText(item['Sourced By'])],
    ['Unit price', price > 0 ? `$${price.toLocaleString('en-US', { maximumFractionDigits: 4 })}` : 'TBD'],
    ['Notes', valueText(item.Notes)],
  ];
  return facts.filter(([, v]) => v && String(v).trim());
}

// Files on an item: images (shown in the gallery) and PDFs (opened as links).
export function itemFiles(item) {
  const list = (v) => (Array.isArray(v) ? v.filter(f => f && f.url) : []);
  return { images: list(item && item.Image), datasheets: list(item && item.Datasheet) };
}

// Text shown on a work-instruction step card.
export function stepParts(step) {
  const slots = step.part_slots
    || (step.child_items && step.child_items.length ? step.child_items : (step.child_item ? [step.child_item] : []))
      .map(c => ({ ...c, quantity: c.quantity || step.quantity || 1 }));
  return slots.filter(s => s && s.id !== null && s.id !== undefined).map(s => {
    const len = parseFloat(s.length);
    const uom = s.uom_symbol || s.uom || (len > 0 ? 'mm' : '');
    return {
      qty: s.quantity || 1,
      pn: s.part_number || '',
      desc: s.description || '',
      length: len > 0 ? `${len}${uom}` : '',
    };
  });
}

export function stepTools(step) {
  const slots = step.tool_slots || (step.tool ? [{ ...step.tool, quantity: 1 }] : []);
  return slots.filter(t => t && t.id !== null && t.id !== undefined)
    .map(t => ({ qty: t.quantity || 1, pn: t.part_number || '', desc: t.description || '' }));
}
