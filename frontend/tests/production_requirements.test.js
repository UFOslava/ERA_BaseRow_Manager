import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../src/api.js', () => ({
  fetchProductionRequirements: vi.fn(),
  recalculateProductionRequirements: vi.fn().mockResolvedValue({ status: 'running' }),
  saveProductionTargets: vi.fn().mockResolvedValue({ status: 'success', targets: [] }),
  fetchProductionTargets: vi.fn()
}));
vi.mock('../src/explorer/router.js', () => ({ navigateToItem: vi.fn() }));
vi.mock('../src/explorer/ui.js', () => ({ showToast: vi.fn() }));

const api = await import('../src/api.js');
const router = await import('../src/explorer/router.js');
const state = await import('../src/explorer/state.js');
const mod = await import('../src/explorer/production-requirements.js');
const settings = await import('../src/production-targets-settings.js');

const CARD = `
  <div id="production-requirements">
    <div id="production-requirements-status"></div>
    <input id="input-production-target" type="number">
    <button id="btn-save-production-target"></button>
    <button id="btn-recalculate-production"></button>
    <div id="production-requirements-body"></div>
  </div>`;

const DATA = {
  status: 'completed', stale: false, calculated_at: Date.now() / 1000, item_id: 3,
  rows: [
    { target_id: 2, target_full_pn: '55-00001 Rev.A', target_description: 'Nova tip', target_quantity: 20, per_unit: 6, required: 120, uom: '' },
    { target_id: 1, target_full_pn: '80-00001 Rev.A', target_description: 'Nova <b>', target_quantity: 5, per_unit: 6, required: 30, uom: '' }
  ],
  total_required: 150, uom: '', own_target: 0, target_count: 2
};

describe('Production Requirements card', () => {
  beforeEach(() => {
    document.body.innerHTML = CARD;
    vi.clearAllMocks();
  });

  it('shows one row per target and the total', () => {
    mod.renderProductionRequirements(DATA);
    const rows = document.querySelectorAll('#production-requirements-body tbody tr');
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain('55-00001 Rev.A');
    expect(rows[0].textContent).toContain('120');
    expect(document.querySelector('tfoot').textContent).toContain('150');
    expect(document.getElementById('production-requirements-status').textContent).toBe('Calculated just now');
    // descriptions are escaped
    expect(document.querySelector('#production-requirements-body').innerHTML).toContain('Nova &lt;b&gt;');
  });

  it('links each target to its item page', () => {
    mod.renderProductionRequirements(DATA);
    document.querySelector('.production-req-link').click();
    expect(router.navigateToItem).toHaveBeenCalledWith(2);
  });

  it('explains an empty table', () => {
    mod.renderProductionRequirements({ ...DATA, rows: [], target_count: 0 });
    expect(document.body.textContent).toContain('No production targets are set yet');
    mod.renderProductionRequirements({ ...DATA, rows: [], target_count: 3 });
    expect(document.body.textContent).toContain('None of the production targets uses this item');
  });

  it('fills the own-target input', () => {
    mod.renderProductionRequirements({ ...DATA, own_target: 20 });
    expect(document.getElementById('input-production-target').value).toBe('20');
  });

  it('polls while the backend recalculates', async () => {
    vi.useFakeTimers();
    api.fetchProductionRequirements
      .mockResolvedValueOnce({ ...DATA, stale: true, status: 'running' })
      .mockResolvedValueOnce(DATA);
    await mod.loadProductionRequirements(3);
    expect(document.getElementById('production-requirements-status').textContent).toContain('Recalculating');
    await vi.advanceTimersByTimeAsync(2100);
    expect(api.fetchProductionRequirements).toHaveBeenCalledTimes(2);
    expect(document.getElementById('production-requirements-status').textContent).toBe('Calculated just now');
    vi.useRealTimers();
  });

  it('saves this item as a target', async () => {
    state.setCurrentItemId(2);
    api.fetchProductionRequirements.mockResolvedValue({ ...DATA, own_target: 20 });
    document.getElementById('input-production-target').value = '20';
    await mod.handleSaveProductionTarget();
    expect(api.saveProductionTargets).toHaveBeenCalledWith({ item_id: 2, quantity: 20 });
  });

  it('refuses a negative target', async () => {
    state.setCurrentItemId(2);
    document.getElementById('input-production-target').value = '-1';
    await mod.handleSaveProductionTarget();
    expect(api.saveProductionTargets).not.toHaveBeenCalled();
  });
});

describe('Settings > Production Targets', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="production-targets-status"></div><div id="production-targets-container"></div><button id="btn-save-production-targets"></button>';
    vi.clearAllMocks();
  });

  it('lists targets, removes one and saves the rest', async () => {
    api.fetchProductionTargets.mockResolvedValue({
      stale: false, calculated_at: 1,
      targets: [{ item_id: 2, quantity: 20, full_pn: '55-00001 Rev.A' }, { item_id: 1, quantity: 5, full_pn: '80-00001 Rev.A' }]
    });
    await settings.loadProductionTargetsSettings();
    expect(document.querySelectorAll('tbody tr').length).toBe(2);
    document.querySelectorAll('.production-target-remove')[0].click();
    document.querySelector('.production-target-qty').value = '7';
    await settings.saveProductionTargetsSettings();
    expect(api.saveProductionTargets).toHaveBeenCalledWith({ targets: [{ item_id: 1, quantity: 7 }] });
  });
});
