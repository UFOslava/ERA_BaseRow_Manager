import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../src/api.js', () => ({
  fetchTopLevelItems: vi.fn(),
  searchItems: vi.fn(),
  fetchItem: vi.fn(),
  fetchProductionRequirements: vi.fn(),
  fetchInstructionSets: vi.fn(),
  fetchInstructionSetDetails: vi.fn(),
}));
vi.mock('../src/explorer/item-page.js', () => ({ showItemPage: vi.fn() }));
vi.mock('../src/explorer/wi-editor.js', () => ({
  evaluateInstructionText: (t) => t,
  openAssemblyInstructionsView: vi.fn(),
  openInstructionStepModal: vi.fn(),
}));
vi.mock('../src/phone/scanner.js', () => ({ openScanner: vi.fn() }));

const api = await import('../src/api.js');
const qr = await import('../src/phone/qr.js');
const model = await import('../src/phone/model.js');
const phone = await import('../src/phone/phone.js');
const gallery = await import('../src/phone/gallery.js');
const wi = await import('../src/phone/wi-cards.js');

const flush = () => new Promise(r => setTimeout(r, 0));

describe('parseScan (what a scanned sticker means)', () => {
  it('reads the Full PN that ERA pn and drawer stickers carry', () => {
    expect(qr.parseScan('50-00015 Rev.C')).toEqual({ kind: 'pn', pn: '50-00015', rev: 'C', fullPn: '50-00015 Rev.C' });
  });

  it('ignores prefixes and suffixes around the Full PN', () => {
    expect(qr.parseScan('ERA:30-00010 Rev.A;lot 7')).toMatchObject({ pn: '30-00010', rev: 'A' });
    expect(qr.parseScan('  x 30-00010 rev b ')).toMatchObject({ pn: '30-00010', rev: 'B' });
  });

  it('keeps a PN without revision', () => {
    expect(qr.parseScan('PN 40-00113')).toEqual({ kind: 'pn', pn: '40-00113', rev: '', fullPn: '40-00113' });
  });

  it('does not take a PN out of a longer number', () => {
    expect(qr.parseScan('123-456789')).toEqual({ kind: 'text', text: '123-456789' });
  });

  it('knows software stickers (40-character commit hash)', () => {
    const hash = '8af15210b282bb41124652da715596a1121bf253';
    expect(qr.parseScan(hash)).toEqual({ kind: 'sw', hash, short: '8af1521' });
  });

  it('opens an item link directly', () => {
    expect(qr.parseScan('https://bom.example/#/item/42')).toEqual({ kind: 'item', id: 42 });
  });

  it('passes other text to search, and nothing for empty scans', () => {
    expect(qr.parseScan('M3 screw')).toEqual({ kind: 'text', text: 'M3 screw' });
    expect(qr.parseScan('   ')).toBeNull();
  });
});

describe('findStickerMatch (exact match only)', () => {
  const items = [
    { id: 1, pn: '30-00010', rev: 'A' },
    { id: 2, pn: '30-00010', rev: 'B' },
    { id: 3, pn: '30-00011', rev: 'A' },
  ];
  it('matches PN and revision', () => {
    expect(qr.findStickerMatch(items, qr.parseScan('30-00010 Rev.B')).id).toBe(2);
  });
  it('opens nothing when the revision is not there', () => {
    expect(qr.findStickerMatch(items, qr.parseScan('30-00010 Rev.C'))).toBeNull();
  });
  it('without a revision, only when one revision exists', () => {
    expect(qr.findStickerMatch(items, qr.parseScan('30-00010'))).toBeNull();
    expect(qr.findStickerMatch(items, qr.parseScan('30-00011')).id).toBe(3);
  });
  it('never matches non-PN scans', () => {
    expect(qr.findStickerMatch(items, qr.parseScan('hello'))).toBeNull();
  });
});

describe('phone model', () => {
  it('switches on touch screens under 1024 px and any window under 600 px', () => {
    expect(model.PHONE_MEDIA_QUERY).toContain('(max-width: 599px)');
    expect(model.PHONE_MEDIA_QUERY).toContain('(pointer: coarse) and (max-width: 1023px)');
  });

  it('normalizes top-level nodes and flat search rows alike', () => {
    const a = model.normalizeItem({ id: 1, part_number: '55-00001', revision: 'B', description: 'Handle', state: 'Engineerig Use', tbd: { price: true }, old_rev: ['x'] });
    expect(a).toMatchObject({ id: 1, pn: '55-00001', rev: 'B', fullPn: '55-00001 Rev.B', desc: 'Handle', state: 'Engineering Use', category: '55' });
    const b = model.normalizeItem({ id: 2, 'Part Number': '30-00002', Revision: 'A', 'Full PN': '30-00002 Rev.A', 'Item description': 'Bracket', State: { value: 'EOL' } });
    expect(b).toMatchObject({ pn: '30-00002', fullPn: '30-00002 Rev.A', desc: 'Bracket', state: 'EOL' });
  });

  it('hides EOL and Discard by default and filters by category', () => {
    const rows = [{ state: 'EOL', category: '30' }, { state: 'Production Use', category: '30' }, { state: 'Production Use', category: '40' }];
    expect(model.filterItems(rows)).toHaveLength(2);
    expect(model.filterItems(rows, { hiddenStates: [], categories: new Set(['30']) })).toHaveLength(2);
  });

  it('lists drawer facts, with TBD for a missing price', () => {
    const facts = model.itemFacts({ State: { value: 'Production Use' }, Manufacturer: [{ value: 'Acme' }], 'Price per unit': 0 });
    expect(facts).toContainEqual(['Manufacturer', 'Acme']);
    expect(facts).toContainEqual(['Unit price', 'TBD']);
  });

  it('builds step parts and tools from slots or legacy fields', () => {
    expect(model.stepParts({ part_slots: [{ id: 1, part_number: '30-1', quantity: 2, length: '15' }] }))
      .toEqual([{ qty: 2, pn: '30-1', desc: '', length: '15mm' }]);
    expect(model.stepParts({ child_item: { id: 4, part_number: '20-1' }, quantity: 3 })[0].qty).toBe(3);
    expect(model.stepTools({ tool: { id: 9, part_number: '90-1' } })).toEqual([{ qty: 1, pn: '90-1', desc: '' }]);
  });
});

const TOP = {
  total: 2,
  items: [
    { id: 1, part_number: '55-00001', revision: 'B', description: 'Handle assy', state: 'Production Use', tbd: { price: true } },
    { id: 2, part_number: '30-00002', revision: 'A', description: 'Bracket', state: 'Production Use', old_rev: ['old'] },
  ],
};
const ITEM = {
  id: 1, 'Full PN': '55-00001 Rev.B', 'Item description': 'Handle assy', State: { value: 'Production Use' },
  Image: [{ url: 'a.png' }, { url: 'b.png' }], Datasheet: [{ url: 'd.pdf', visible_name: 'Sheet.pdf' }],
  contained_items: [{ id: 2, part_number: '30-00002', revision: 'A', description: 'Bracket', amount_label: '2 pcs' }],
  containing_items: [],
};

function setupDom() {
  document.body.innerHTML = '<header class="app-header"></header><main id="bom-explorer-view"><section id="phone-view"></section></main>';
  phone._resetPhoneForTests();
  phone.initPhone();
}

describe('phone list and drawer', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.fetchTopLevelItems.mockResolvedValue(TOP);
    api.fetchItem.mockResolvedValue(ITEM);
    api.fetchProductionRequirements.mockResolvedValue({ rows: [{ target_id: 9, target_full_pn: '80-00001 Rev.C', target_quantity: 5, per_unit: 2, required: 10 }], total_required: 10, uom: 'pcs', target_count: 1 });
    api.fetchInstructionSets.mockResolvedValue([{ set_index: 1, step_count: 3 }]);
    setupDom();
  });

  it('lists top-level items with their flags', async () => {
    phone.showPhoneExplorer();
    await flush();
    const rows = document.querySelectorAll('.ph-row');
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain('55-00001 Rev.B');
    expect(rows[0].querySelector('.prob-badge.tbd')).not.toBeNull();
    expect(rows[1].querySelector('.prob-badge.old-rev')).not.toBeNull();
    expect(document.querySelector('.ph-more').hidden).toBe(true);
  });

  it('opens a drawer under the tapped row, one at a time', async () => {
    phone.showPhoneExplorer();
    await flush();
    document.querySelector('.ph-row[data-id="1"] .ph-row-head').click();
    await flush(); await flush();
    const drawer = document.querySelector('.ph-row[data-id="1"] .ph-drawer');
    expect(drawer.hidden).toBe(false);
    expect(drawer.querySelectorAll('.ph-photo')).toHaveLength(2);
    expect(drawer.querySelector('.ph-file').textContent).toContain('Sheet.pdf');
    expect(drawer.textContent).toContain('80-00001 Rev.C');
    expect(drawer.querySelector('.ph-set').textContent).toContain('3 steps');
    expect(drawer.querySelector('.ph-full-link').getAttribute('href')).toBe('#/item/1');

    document.querySelector('.ph-row[data-id="2"] .ph-row-head').click();
    await flush();
    expect(document.querySelector('.ph-row[data-id="1"] .ph-drawer').hidden).toBe(true);
    expect(document.querySelectorAll('.ph-row.open')).toHaveLength(1);
  });

  it('searches and shows a count', async () => {
    api.searchItems.mockResolvedValue([{ id: 2, 'Part Number': '30-00002', Revision: 'A', 'Item description': 'Bracket', State: { value: 'Production Use' } }]);
    await phone.runSearch('bracket');
    expect(api.searchItems).toHaveBeenCalledWith('bracket', 200);
    expect(document.querySelectorAll('.ph-row')).toHaveLength(1);
    expect(document.querySelector('.ph-list-count').textContent).toBe('1 result');
    expect(document.querySelector('.ph-row mark').textContent.toLowerCase()).toBe('bracket');
  });

  it('a sticker scan opens the exact item', async () => {
    api.searchItems.mockResolvedValue([
      { id: 7, 'Part Number': '30-00010', Revision: 'A', State: { value: 'Production Use' } },
      { id: 8, 'Part Number': '30-00010', Revision: 'B', State: { value: 'Production Use' } },
    ]);
    await phone.handleScan('ERA 30-00010 Rev.B #3');
    await flush();
    expect(api.searchItems).toHaveBeenCalledWith('30-00010', 200);
    expect(document.getElementById('ph-search').value).toBe('30-00010 Rev.B');
    expect(document.querySelector('.ph-row.open').dataset.id).toBe('8');
  });

  it('a scan with an unknown revision opens nothing and says so', async () => {
    api.searchItems.mockResolvedValue([{ id: 7, 'Part Number': '30-00010', Revision: 'A' }]);
    await phone.handleScan('30-00010 Rev.Z');
    expect(document.querySelector('.ph-row.open')).toBeNull();
    expect(document.querySelector('.ph-note').textContent).toContain('30-00010 Rev.Z is not in the BOM Tool');
  });

  it('a software sticker shows a note and does not search', async () => {
    await phone.handleScan('8af15210b282bb41124652da715596a1121bf253');
    expect(api.searchItems).not.toHaveBeenCalled();
    expect(document.querySelector('.ph-note').textContent).toContain('commit 8af1521');
  });
});

describe('phone gallery', () => {
  it('opens full screen, counts photos and closes', () => {
    document.body.innerHTML = '';
    const close = gallery.openGallery([{ url: 'a.png' }, { url: 'b.png' }], 0);
    const el = document.getElementById('ph-gallery');
    expect(el.hidden).toBe(false);
    expect(el.querySelectorAll('.ph-gallery-slide img')).toHaveLength(2);
    expect(el.querySelector('.ph-gallery-count').textContent).toBe('1 of 2');
    close();
    expect(el.hidden).toBe(true);
  });

  it('does nothing without photos', () => {
    expect(gallery.openGallery([], 0)).toBeNull();
  });
});

describe('instruction cards', () => {
  it('renders one read-only card per step with an editor-only Edit button', async () => {
    document.body.innerHTML = '';
    api.fetchInstructionSetDetails.mockResolvedValue({
      steps: [
        { id: 11, action: 'Place', description: 'Put <it> down', part_slots: [{ id: 1, part_number: '30-1', quantity: 2 }], photo: [{ url: 's.png' }] },
        { id: 12, action: 'Screw', description: 'Fasten' },
      ],
    });
    await wi.openInstructionCards(1, 1, '55-00001 Rev.B Handle');
    const el = document.getElementById('ph-wi');
    const cards = el.querySelectorAll('.ph-wi-card');
    expect(cards).toHaveLength(2);
    expect(cards[0].textContent).toContain('Step 1 of 2');
    expect(cards[0].innerHTML).toContain('Put &lt;it&gt; down');
    expect(cards[0].querySelector('.ph-wi-photo')).not.toBeNull();
    expect(el.querySelector('.ph-wi-edit').classList.contains('requires-editor')).toBe(true);
    expect(el.querySelectorAll('.ph-dot')).toHaveLength(2);
    expect(el.querySelector('.ph-wi-pos').textContent).toBe('Step 1 of 2');
  });
});
