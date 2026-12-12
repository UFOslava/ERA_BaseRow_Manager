// What a scanned code means for the phone search. Pure functions, unit-tested.
//
// ERA stickers come from the Label Printer project:
//  - "pn" and "drawer" labels: QR = the Full PN as written in the data file, e.g. "50-00015 Rev.C".
//  - "sw" labels: QR = the full 40-character git commit hash of a software build.
// A scan may carry extra text around the Full PN (prefixes, suffixes); it is ignored.

const PN_RE = /(?:^|[^0-9])(\d{2})-(\d{5})(?![0-9])(?:\s*(?:rev(?:ision)?\.?|r\.?)\s*([a-z0-9]{1,3})(?![a-z0-9]))?/i;
const HASH_RE = /(?:^|[^0-9a-f])([0-9a-f]{40})(?![0-9a-f])/i;
const ITEM_LINK_RE = /#\/item\/(\d+)/;

// -> { kind: 'item', id } | { kind: 'pn', pn, rev, fullPn } | { kind: 'sw', hash, short } | { kind: 'text', text } | null
export function parseScan(raw) {
  const text = String(raw ?? '').replace(/\s+/g, ' ').trim();
  if (!text) return null;

  const link = text.match(ITEM_LINK_RE);
  if (link) return { kind: 'item', id: Number(link[1]) };

  const pn = text.match(PN_RE);
  if (pn) {
    const part = `${pn[1]}-${pn[2]}`;
    const rev = pn[3] ? pn[3].toUpperCase() : '';
    return { kind: 'pn', pn: part, rev, fullPn: rev ? `${part} Rev.${rev}` : part };
  }

  const hash = text.match(HASH_RE);
  if (hash) return { kind: 'sw', hash: hash[1].toLowerCase(), short: hash[1].slice(0, 7).toLowerCase() };

  return { kind: 'text', text };
}

const clean = (v) => String(v ?? '').trim().toUpperCase();

// The one item a sticker names, or null. With a revision: same PN and revision.
// Without one: the PN alone, and only when a single revision of it exists.
export function findStickerMatch(items, scan) {
  if (!scan || scan.kind !== 'pn' || !Array.isArray(items)) return null;
  const samePn = items.filter(i => clean(i.pn) === scan.pn);
  if (scan.rev) return samePn.find(i => clean(i.rev) === scan.rev) || null;
  return samePn.length === 1 ? samePn[0] : null;
}
