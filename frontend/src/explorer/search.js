// Item search: matching, ranking and highlighting for the BOM explorer.
// Pure functions, no DOM or app state, so they can be unit-tested directly.
// The backend mirrors these rules in backend/app/item_search.py.

// Turn any Baserow value (string, number, link-row list, select object) into plain text.
export function valueText(v) {
  if (v === null || v === undefined) return '';
  if (typeof v === 'string') return v;
  if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  if (Array.isArray(v)) return v.map(valueText).filter(Boolean).join(' ');
  if (typeof v === 'object') return valueText(v.value ?? v.name ?? '');
  return String(v);
}

// Lowercase, fold unicode look-alikes (micro sign, Greek mu, Ohm sign, full-width digits).
export function normalizeText(str) {
  let s = valueText(str);
  try { s = s.normalize('NFKC'); } catch { /* old engines */ }
  return s.toLowerCase().replace(/[µμ]/g, 'u').replace(/[Ωω]/g, 'ohm');
}

export function stripDividers(str) {
  return normalizeText(str).replace(/[^a-z0-9]/g, '');
}

export function hasNumericChar(str) {
  return /\d/.test(valueText(str));
}

const pick = (item, keys) => {
  for (const k of keys) {
    const v = item[k];
    if (v !== undefined && v !== null && valueText(v) !== '') return v;
  }
  return '';
};

// Searchable fields of an item, labelled. Works for tree nodes (snake_case),
// flat rows (Baserow field names) and normalized flat items.
export function itemSearchFields(item) {
  if (!item || typeof item !== 'object') return [];
  return [
    { key: 'pn', label: 'PN', value: valueText(pick(item, ['part_number', 'Part Number', 'pn', 'pn_number'])) },
    { key: 'full_pn', label: 'Full PN', value: valueText(pick(item, ['Full PN', 'full_pn', 'Full Part Number'])) },
    { key: 'description', label: 'Description', value: valueText(pick(item, ['description', 'Item description', 'Description', 'desc'])) },
    { key: 'search_helper', label: 'Search helper', value: valueText(pick(item, ['search_helper', 'Search helper', 'Search Helper'])) },
    { key: 'external_pn', label: 'MPN', value: valueText(pick(item, ['external_pn', 'External PN', 'External Part Number', 'Ext PN', 'Manufacturer PN', 'Supplier PN', 'external_part_number'])) },
    { key: 'manufacturer', label: 'Manufacturer', value: valueText(pick(item, ['manufacturer', 'Manufacturer'])) },
    { key: 'notes', label: 'Notes', value: valueText(pick(item, ['notes', 'Notes', 'Comments', 'Remarks'])) },
    { key: 'revision', label: 'Rev', value: valueText(pick(item, ['revision', 'Revision', 'Rev'])) },
    { key: 'pcb_symbol', label: 'PCB symbol', value: valueText(pick(item, ['pcb_symbol', 'PCB Symbol', 'Designator', 'RefDes'])) },
  ].filter(f => f.value);
}

export function queryTokens(query) {
  return normalizeText(query).split(/\s+/).filter(t => t.length > 0);
}

function tokenMatchesText(token, text) {
  const norm = normalizeText(text);
  if (norm.includes(token)) return true;
  const stripped = stripDividers(token);
  return stripped.length > 0 && stripDividers(text).includes(stripped);
}

// mode 'all': every token must appear in some field; 'any': at least one token.
export function itemMatchesQuery(item, query, mode = 'all') {
  if (!query || typeof query !== 'string' || !query.trim()) return true;
  if (!item || typeof item !== 'object') return false;
  const tokens = queryTokens(query);
  if (tokens.length === 0) return true;
  const fields = itemSearchFields(item);
  const matchToken = (token) => fields.some(f => tokenMatchesText(token, f.value));
  return mode === 'any' ? tokens.some(matchToken) : tokens.every(matchToken);
}

// Fields that contain at least one query token (for showing why a row matched).
export function matchedFields(item, query) {
  const tokens = queryTokens(query);
  if (tokens.length === 0) return [];
  return itemSearchFields(item).filter(f => tokens.some(t => tokenMatchesText(t, f.value)));
}

// Exact hit on a part-number-like field (PN, Full PN, search helper, MPN), ignoring case and dividers.
export function isDirectPnOrSearchHelperMatch(item, query) {
  if (!query || typeof query !== 'string') return false;
  const q = normalizeText(query).trim();
  if (!q || !hasNumericChar(q)) return false;
  if (!item || typeof item !== 'object') return false;
  const qStripped = stripDividers(q);
  return itemSearchFields(item)
    .filter(f => ['pn', 'full_pn', 'search_helper', 'external_pn'].includes(f.key))
    .some(f => {
      const v = normalizeText(f.value).trim();
      return v === q || (qStripped.length > 0 && stripDividers(v) === qStripped);
    });
}

function escapeHtmlLocal(s) {
  return String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// Character ranges [start, end) in `text` that match any query token,
// either literally or with dividers ignored ("4000123" marks "40-00123").
export function matchRanges(text, query) {
  const raw = valueText(text);
  const tokens = queryTokens(query);
  if (!raw || tokens.length === 0) return [];

  // Map each normalized char back to its source index (NFKC/ohm can change lengths).
  const normChars = [];
  const normSrc = [];
  for (let i = 0; i < raw.length; i++) {
    const n = normalizeText(raw[i]);
    for (const c of n) { normChars.push(c); normSrc.push(i); }
  }
  const norm = normChars.join('');
  const alnumIdx = [];
  for (let i = 0; i < normChars.length; i++) if (/[a-z0-9]/.test(normChars[i])) alnumIdx.push(i);
  const alnum = alnumIdx.map(i => normChars[i]).join('');

  const ranges = [];
  const addNorm = (s, e) => ranges.push([normSrc[s], normSrc[e - 1] + 1]);
  for (const token of tokens) {
    let found = false;
    let from = 0;
    let at;
    while ((at = norm.indexOf(token, from)) !== -1) {
      addNorm(at, at + token.length);
      found = true;
      from = at + token.length;
    }
    if (found) continue;
    const st = stripDividers(token);
    if (!st) continue;
    from = 0;
    while ((at = alnum.indexOf(st, from)) !== -1) {
      addNorm(alnumIdx[at], alnumIdx[at + st.length - 1] + 1);
      from = at + st.length;
    }
  }
  ranges.sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const r of ranges) {
    const last = merged[merged.length - 1];
    if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
    else merged.push([...r]);
  }
  return merged;
}

// HTML-escaped text with every query-token hit wrapped in <mark>.
export function highlightText(text, query) {
  const raw = valueText(text);
  if (!raw) return '';
  if (!query) return escapeHtmlLocal(raw);
  const ranges = matchRanges(raw, query);
  let out = '';
  let pos = 0;
  for (const [s, e] of ranges) {
    out += escapeHtmlLocal(raw.slice(pos, s)) + '<mark>' + escapeHtmlLocal(raw.slice(s, e)) + '</mark>';
    pos = e;
  }
  return out + escapeHtmlLocal(raw.slice(pos));
}
