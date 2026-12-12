import {
  fetchProductionRequirements, recalculateProductionRequirements, saveProductionTargets
} from '../api.js';
import { escapeHtml } from '../escape.js';
import { navigateToItem } from './router.js';
import { currentItemId } from './state.js';
import { showToast } from './ui.js';

// Item page: "Production Requirements" card. One row per production target (a deliverable
// product, e.g. 20 Nova tips and 5 Novas) that uses this item, with the quantity per unit and the
// total needed. The backend calculates it with the Inventory Requirement Report's helpers and
// stores the result; while it recalculates, this card polls until the numbers are fresh.

const POLL_MS = 2000;
const MAX_POLLS = 30;
let pollTimer = null;
let renderToken = 0;

export function formatQty(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '';
  return n.toLocaleString('en-US', { maximumFractionDigits: 3 });
}

function formatAge(epochSeconds) {
  if (!epochSeconds) return '';
  const secs = Math.max(0, Math.round(Date.now() / 1000 - epochSeconds));
  if (secs < 60) return 'just now';
  const mins = Math.round(secs / 60);
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  return hours < 48 ? `${hours} h ago` : `${Math.round(hours / 24)} days ago`;
}

function statusText(data) {
  if (data.status === 'failed' && data.error) return `Calculation failed: ${data.error}`;
  if (data.stale || data.status === 'running') {
    return data.calculated_at ? `Recalculating… (shown: ${formatAge(data.calculated_at)})` : 'Calculating…';
  }
  return data.calculated_at ? `Calculated ${formatAge(data.calculated_at)}` : '';
}

export function renderProductionRequirements(data, container = document.getElementById('production-requirements')) {
  if (!container) return;
  const rows = Array.isArray(data.rows) ? data.rows : [];
  const uom = data.uom ? ` ${escapeHtml(data.uom)}` : '';

  const statusEl = container.querySelector('#production-requirements-status');
  if (statusEl) statusEl.textContent = statusText(data);

  const targetInput = container.querySelector('#input-production-target');
  if (targetInput && document.activeElement !== targetInput) {
    targetInput.value = data.own_target ? String(data.own_target) : '';
  }

  const body = container.querySelector('#production-requirements-body');
  if (!body) return;
  if (rows.length === 0) {
    const why = data.target_count
      ? 'None of the production targets uses this item.'
      : 'No production targets are set yet. Set a target quantity on a product page.';
    body.innerHTML = `<div class="production-req-empty">${why}</div>`;
    return;
  }
  const lines = rows.map(r => `
      <tr>
        <td><a href="#" class="production-req-link" data-item-id="${Number(r.target_id)}">${escapeHtml(r.target_full_pn || '')}</a>
          <div class="production-req-desc">${escapeHtml(r.target_description || '')}</div></td>
        <td class="num">${formatQty(r.target_quantity)}</td>
        <td class="num">${formatQty(r.per_unit)}${uom}</td>
        <td class="num"><strong>${formatQty(r.required)}${uom}</strong></td>
      </tr>`).join('');
  body.innerHTML = `
    <table class="production-req-table">
      <thead><tr><th>Production target</th><th class="num">Target qty</th><th class="num">Per unit</th><th class="num">Required</th></tr></thead>
      <tbody>${lines}</tbody>
      <tfoot><tr><td colspan="3">Total required</td><td class="num"><strong>${formatQty(data.total_required)}${uom}</strong></td></tr></tfoot>
    </table>`;
  body.querySelectorAll('.production-req-link').forEach(a => {
    a.addEventListener('click', (e) => {
      e.preventDefault();
      navigateToItem(Number(a.dataset.itemId));
    });
  });
}

function stopPolling() {
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = null;
}

// Load and show the card for itemId; polls while the backend recalculates.
export async function loadProductionRequirements(itemId) {
  const container = document.getElementById('production-requirements');
  if (!container) return;
  stopPolling();
  const token = ++renderToken;
  let polls = 0;

  const load = async () => {
    let data;
    try {
      data = await fetchProductionRequirements(itemId);
    } catch (error) {
      if (token !== renderToken) return;
      const statusEl = container.querySelector('#production-requirements-status');
      if (statusEl) statusEl.textContent = 'Production requirements are not available.';
      return;
    }
    if (token !== renderToken) return; // the user moved to another item
    renderProductionRequirements(data, container);
    const busy = data.stale || data.status === 'running';
    if (busy && data.status !== 'failed' && polls < MAX_POLLS) {
      polls += 1;
      pollTimer = setTimeout(load, POLL_MS);
    }
  };
  await load();
}

export async function handleSaveProductionTarget() {
  const input = document.getElementById('input-production-target');
  const itemId = currentItemId;
  if (!input || !itemId) return;
  const raw = input.value.trim();
  const quantity = raw === '' ? 0 : Number(raw);
  if (!Number.isFinite(quantity) || quantity < 0) {
    showToast('Enter a target quantity of 0 or more.', 'error');
    return;
  }
  try {
    await saveProductionTargets({ item_id: itemId, quantity });
    showToast(quantity > 0 ? `Production target set to ${formatQty(quantity)}.` : 'Production target removed.');
    await loadProductionRequirements(itemId);
  } catch (error) {
    showToast(error.message, 'error');
  }
}

export async function handleRecalculateProductionRequirements() {
  if (!currentItemId) return;
  try {
    await recalculateProductionRequirements();
    await loadProductionRequirements(currentItemId);
  } catch (error) {
    showToast(error.message, 'error');
  }
}

export function initProductionRequirements() {
  const save = document.getElementById('btn-save-production-target');
  if (save) save.addEventListener('click', handleSaveProductionTarget);
  const input = document.getElementById('input-production-target');
  if (input) input.addEventListener('keydown', (e) => { if (e.key === 'Enter') handleSaveProductionTarget(); });
  const recalc = document.getElementById('btn-recalculate-production');
  if (recalc) recalc.addEventListener('click', handleRecalculateProductionRequirements);
}
