import { fetchProductionTargets, saveProductionTargets } from './api.js';
import { escapeHtml } from './escape.js';

// Settings > Production Targets: the deliverable products the workshop plans to build
// (e.g. 20 Nova tips, 5 Novas). Targets are added from an item's page; here they can be
// changed or removed together. Every item page shows what these targets need of it.

function fmt(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString('en-US', { maximumFractionDigits: 3 }) : '';
}

export function renderProductionTargets(summary, container = document.getElementById('production-targets-container')) {
  if (!container) return;
  const targets = Array.isArray(summary.targets) ? summary.targets : [];
  if (targets.length === 0) {
    container.innerHTML = '<p class="tab-description">No production targets yet. Open a product page and enter its quantity under Production Requirements.</p>';
    return;
  }
  const rows = targets.map(t => `
      <tr data-item-id="${Number(t.item_id)}">
        <td><a href="/#/item/${Number(t.item_id)}">${escapeHtml(t.full_pn || `#${t.item_id}`)}</a>${t.missing ? ' <span class="status-warning-badge" title="Item not found in Baserow">!</span>' : ''}</td>
        <td>${escapeHtml(t.description || '')}</td>
        <td><input type="number" class="form-input production-target-qty" min="0" step="any" value="${escapeHtml(String(t.quantity))}" style="width: 7rem;"></td>
        <td><button type="button" class="btn btn-secondary btn-sm production-target-remove" title="Remove target"><i class="fa-solid fa-trash"></i></button></td>
      </tr>`).join('');
  container.innerHTML = `
    <table class="production-req-table">
      <thead><tr><th>Product</th><th>Description</th><th>Quantity</th><th></th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
  container.querySelectorAll('.production-target-remove').forEach(btn => {
    btn.addEventListener('click', () => btn.closest('tr').remove());
  });
}

export function collectProductionTargets(container = document.getElementById('production-targets-container')) {
  if (!container) return [];
  return Array.from(container.querySelectorAll('tbody tr')).map(tr => ({
    item_id: Number(tr.dataset.itemId),
    quantity: Number(tr.querySelector('.production-target-qty').value || 0)
  }));
}

export async function loadProductionTargetsSettings() {
  const container = document.getElementById('production-targets-container');
  if (!container) return;
  const status = document.getElementById('production-targets-status');
  try {
    const summary = await fetchProductionTargets();
    renderProductionTargets(summary, container);
    if (status) {
      const when = summary.calculated_at ? new Date(summary.calculated_at * 1000).toLocaleString() : 'not yet';
      status.textContent = summary.stale ? 'Recalculating requirements…' : `Requirements calculated: ${when}`;
    }
  } catch (err) {
    container.innerHTML = `<p class="tab-description">Could not load production targets: ${escapeHtml(err.message)}</p>`;
  }
}

export async function saveProductionTargetsSettings(showToast = () => {}) {
  const targets = collectProductionTargets();
  if (targets.some(t => !Number.isFinite(t.quantity) || t.quantity < 0)) {
    showToast('Quantities must be 0 or more.', 'error');
    return false;
  }
  try {
    await saveProductionTargets({ targets });
    showToast('Production targets saved. Requirements are being recalculated.');
    await loadProductionTargetsSettings();
    return true;
  } catch (err) {
    showToast(err.message, 'error');
    return false;
  }
}

export function initProductionTargetsSettings(showToast) {
  const btn = document.getElementById('btn-save-production-targets');
  if (btn) btn.addEventListener('click', () => saveProductionTargetsSettings(showToast));
}
