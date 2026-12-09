// Item lifecycle state names.
// Baserow stored the Engineering state as "Engineerig Use" (a typo). The UI always shows and
// sends "Engineering Use"; the backend maps it to whichever spelling the state table holds,
// so the UI keeps working before and after the state row is renamed in Baserow.

export const ENGINEERING_USE = 'Engineering Use';
export const LEGACY_ENGINEERING_USE = 'Engineerig Use';

// The name to show or send for a state value read from a row.
export function canonicalStateName(name) {
  if (name === null || name === undefined) return name;
  const s = String(name);
  return s.trim().toLowerCase() === LEGACY_ENGINEERING_USE.toLowerCase() ? ENGINEERING_USE : s;
}

// Look up a per-state value (such as a colour) under either spelling.
export function lookupByState(map, name) {
  if (!map || !name) return undefined;
  if (map[name] !== undefined) return map[name];
  const canonical = canonicalStateName(name);
  if (map[canonical] !== undefined) return map[canonical];
  if (canonical === ENGINEERING_USE) return map[LEGACY_ENGINEERING_USE];
  return undefined;
}
