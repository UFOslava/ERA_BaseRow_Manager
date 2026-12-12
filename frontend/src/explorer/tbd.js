import { fetchTbdItems } from '../api.js';
import { escapeHtml } from '../escape.js';
import { navigateToItem } from './router.js';

// Item markers, which replaced the retired BOM problems finder (2026-12-12):
// - TBD price / manufacturer. A price of 0 (or none) means "not known yet", never "free"; the
//   backend (app/tbd.py) decides which items carry it: tbd = { price: bool, manufacturer: bool }.
// - Old rev: an active assembly whose BOM points at an older revision of a part (app/old_rev.py);
//   old_rev = ["<child> -> current <rev>", ...].
// This module shows the badges on tree rows and the item page, and the "TBD" button in the
// explorer toolbar with the count and the list of items to work through.

export function tbdLabels(tbd) {
  if (!tbd) return [];
  const out = [];
  if (tbd.price) out.push('Price TBD');
  if (tbd.manufacturer) out.push('Manufacturer TBD');
  return out;
}

export function tbdBadgeHtml(tbd) {
  const labels = tbdLabels(tbd);
  if (labels.length === 0) return '';
  return `<span class="prob-badge tbd" title="${escapeHtml(labels.join(', '))}">TBD</span>`;
}

export function oldRevBadgeHtml(oldRev) {
  if (!Array.isArray(oldRev) || oldRev.length === 0) return '';
  return `<span class="prob-badge old-rev" title="${escapeHtml(oldRev.join('\n'))}">Old rev</span>`;
}

// Tree / list row: TBD and Old rev badges, or "Ok" when the item carries neither.
export function markerBadgesHtml(tbd, oldRev) {
  const html = tbdBadgeHtml(tbd) + oldRevBadgeHtml(oldRev);
  return html || '<span class="prob-badge ok">✓ Ok</span>';
}

// Item page: one badge per TBD field and an Old rev badge, next to the title.
export function renderItemTbdBadges(tbd, container = document.getElementById('title-tbd'), oldRev = []) {
  if (!container) return;
  container.innerHTML = tbdLabels(tbd)
    .map(l => `<span class="prob-badge tbd">${escapeHtml(l)}</span>`)
    .join('') + oldRevBadgeHtml(oldRev);
  container.style.display = container.innerHTML ? 'inline-flex' : 'none';
}

let lastSummary = null;

export function renderTbdButton(summary, btn = document.getElementById('btn-tbd')) {
  if (!btn) return;
  const count = summary ? summary.item_count : null;
  const countEl = btn.querySelector('.tbd-count');
  if (countEl) countEl.textContent = count === null || count === undefined ? '…' : String(count);
  btn.title = summary
    ? `Items still TBD: ${summary.price_count} without a price, ${summary.manufacturer_count} without a manufacturer`
    : 'Items with a TBD price or manufacturer';
  btn.classList.toggle('has-tbd', !!count);
}

export async function refreshTbdSummary() {
  try {
    lastSummary = await fetchTbdItems();
  } catch (e) {
    console.error('Failed to load TBD items', e);
    lastSummary = null;
  }
  renderTbdButton(lastSummary);
  return lastSummary;
}

function sectionHtml(title, entries, withDetail = false) {
  if (!entries || entries.length === 0) {
    return `<h3 class="tbd-section-title">${escapeHtml(title)} (0)</h3><p class="tbd-empty">Nothing left here.</p>`;
  }
  const rows = entries.map(e => `
    <li class="tbd-entry" data-item-id="${Number(e.id)}" tabindex="0">
      <span class="tbd-entry-pn">${escapeHtml(e.full_pn || '')}</span>
      <span class="tbd-entry-desc">${escapeHtml(e.description || '')}${withDetail && e.detail ? `<br><small>${escapeHtml(e.detail)}</small>` : ''}</span>
    </li>`).join('');
  return `<h3 class="tbd-section-title">${escapeHtml(title)} (${entries.length})</h3><ul class="tbd-list">${rows}</ul>`;
}

export function renderTbdModalBody(summary) {
  if (!summary) return '<p class="tbd-empty">Could not load the TBD list.</p>';
  return sectionHtml('Price TBD', summary.price) + sectionHtml('Manufacturer TBD', summary.manufacturer)
    + sectionHtml('Old revision in BOM', summary.old_rev || [], true);
}

export function closeTbdModal() {
  const modal = document.getElementById('tbd-modal');
  if (modal) modal.remove();
}

export async function openTbdModal() {
  closeTbdModal();
  const modal = document.createElement('div');
  modal.id = 'tbd-modal';
  modal.className = 'modal-overlay open';
  modal.innerHTML = `
    <div class="modal-content tbd-modal-content">
      <div class="modal-header">
        <h2>Items still TBD</h2>
        <button class="btn-close" id="btn-close-tbd-modal">&times;</button>
      </div>
      <p class="tbd-intro">A price of 0 or no price counts as TBD, so cost totals that include these parts are marked incomplete. Built assemblies, kit and blackbox contents, and EOL or Obsolete items are left out.</p>
      <div class="modal-body tbd-modal-body"><div class="loading-spinner">Loading…</div></div>
    </div>`;
  document.body.appendChild(modal);
  modal.addEventListener('click', (e) => {
    if (e.target === modal || e.target.id === 'btn-close-tbd-modal') {
      closeTbdModal();
      return;
    }
    const entry = e.target.closest('.tbd-entry');
    if (entry) {
      closeTbdModal();
      navigateToItem(Number(entry.dataset.itemId));
    }
  });
  modal.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeTbdModal();
    if (e.key === 'Enter' && e.target.classList && e.target.classList.contains('tbd-entry')) e.target.click();
  });
  const summary = await refreshTbdSummary();
  const body = modal.querySelector('.tbd-modal-body');
  if (body) body.innerHTML = renderTbdModalBody(summary);
}

export function initTbdButton() {
  const btn = document.getElementById('btn-tbd');
  if (!btn) return;
  btn.addEventListener('click', openTbdModal);
  refreshTbdSummary();
}
