import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../src/api.js', () => ({ fetchTbdItems: vi.fn() }));
vi.mock('../src/explorer/router.js', () => ({ navigateToItem: vi.fn() }));

const api = await import('../src/api.js');
const router = await import('../src/explorer/router.js');
const mod = await import('../src/explorer/tbd.js');

const SUMMARY = {
  price_count: 2,
  manufacturer_count: 1,
  item_count: 2,
  price: [
    { id: 3, full_pn: '20-00003 Rev.A', description: 'Fitting <b>' },
    { id: 4, full_pn: '40-00004 Rev.A', description: 'LED' }
  ],
  manufacturer: [{ id: 3, full_pn: '20-00003 Rev.A', description: 'Fitting <b>' }],
  old_rev_count: 1,
  old_rev: [{ id: 9, full_pn: '55-00009 Rev.A', description: 'Tray', detail: '50-00007 Rev.A -> current 50-00007 Rev.B' }]
};

describe('TBD badges', () => {
  it('shows no badge when nothing is TBD', () => {
    expect(mod.tbdBadgeHtml(null)).toBe('');
    expect(mod.tbdBadgeHtml({ price: false, manufacturer: false })).toBe('');
  });

  it('names what is TBD in the badge title', () => {
    const html = mod.tbdBadgeHtml({ price: true, manufacturer: true });
    expect(html).toContain('class="prob-badge tbd"');
    expect(html).toContain('title="Price TBD, Manufacturer TBD"');
  });

  it('item page shows one badge per TBD field and hides when clear', () => {
    document.body.innerHTML = '<span id="title-tbd"></span>';
    const el = document.getElementById('title-tbd');
    mod.renderItemTbdBadges({ price: true, manufacturer: false });
    expect(el.textContent).toBe('Price TBD');
    expect(el.style.display).toBe('inline-flex');
    mod.renderItemTbdBadges(null);
    expect(el.innerHTML).toBe('');
    expect(el.style.display).toBe('none');
  });
});

describe('Row markers (replace the problems column)', () => {
  it('shows Ok when an item carries no marker', () => {
    expect(mod.markerBadgesHtml(null, [])).toContain('✓ Ok');
    expect(mod.markerBadgesHtml({ price: false, manufacturer: false }, undefined)).toContain('✓ Ok');
  });

  it('shows TBD and Old rev badges together', () => {
    const html = mod.markerBadgesHtml({ price: true, manufacturer: false }, ['50-00007 Rev.A -> current 50-00007 Rev.B']);
    expect(html).toContain('>TBD<');
    expect(html).toContain('>Old rev<');
    expect(html).toContain('title="50-00007 Rev.A -&gt; current 50-00007 Rev.B"');
    expect(html).not.toContain('Ok');
  });

  it('item page adds an Old rev badge next to the TBD ones', () => {
    document.body.innerHTML = '<span id="title-tbd"></span>';
    mod.renderItemTbdBadges({ price: false, manufacturer: true }, undefined, ['x -> current y']);
    const el = document.getElementById('title-tbd');
    expect(el.textContent).toBe('Manufacturer TBDOld rev');
  });
});

describe('TBD toolbar button and list', () => {
  beforeEach(() => {
    document.body.innerHTML = '<button id="btn-tbd">TBD<span class="tbd-count"></span></button>';
    api.fetchTbdItems.mockReset();
    router.navigateToItem.mockReset();
  });

  it('shows the item count and a breakdown in the title', async () => {
    api.fetchTbdItems.mockResolvedValue(SUMMARY);
    await mod.refreshTbdSummary();
    const btn = document.getElementById('btn-tbd');
    expect(btn.querySelector('.tbd-count').textContent).toBe('2');
    expect(btn.title).toContain('2 without a price, 1 without a manufacturer');
    expect(btn.classList.contains('has-tbd')).toBe(true);
  });

  it('lists TBD items, escapes text, and opens an item on click', async () => {
    api.fetchTbdItems.mockResolvedValue(SUMMARY);
    await mod.openTbdModal();
    const modal = document.getElementById('tbd-modal');
    expect(modal.textContent).toContain('Price TBD (2)');
    expect(modal.textContent).toContain('Manufacturer TBD (1)');
    expect(modal.innerHTML).toContain('Fitting &lt;b&gt;');
    expect(modal.textContent).toContain('Old revision in BOM (1)');
    expect(modal.textContent).toContain('50-00007 Rev.A -> current 50-00007 Rev.B');
    modal.querySelector('.tbd-entry[data-item-id="4"]').click();
    expect(router.navigateToItem).toHaveBeenCalledWith(4);
    expect(document.getElementById('tbd-modal')).toBeNull();
  });

  it('says so when the list cannot load', async () => {
    api.fetchTbdItems.mockRejectedValue(new Error('down'));
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
    await mod.openTbdModal();
    expect(document.getElementById('tbd-modal').textContent).toContain('Could not load the TBD list.');
    spy.mockRestore();
  });
});
