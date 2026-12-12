// Work instructions on a phone: one read-only card per step, swiped sideways.
// The Edit button (editors only) opens the existing step editor on that step.
import { fetchInstructionSetDetails } from '../api.js';
import { escapeHtml } from '../escape.js';
import { showItemPage } from '../explorer/item-page.js';
import { currentInstructionSteps } from '../explorer/state.js';
import { evaluateInstructionText, openAssemblyInstructionsView, openInstructionStepModal } from '../explorer/wi-editor.js';
import { openGallery } from './gallery.js';
import { stepParts, stepTools } from './model.js';
import { closeAllOverlays, openOverlay } from './overlay.js';

let root = null;

function ensureRoot() {
  if (root && document.body.contains(root)) return root;
  root = document.createElement('div');
  root.id = 'ph-wi';
  root.className = 'ph-sheet ph-wi';
  root.hidden = true;
  root.setAttribute('role', 'dialog');
  root.innerHTML = `
    <div class="ph-sheet-top">
      <div class="ph-sheet-title"><span class="ph-wi-title"></span><small class="ph-wi-sub"></small></div>
      <button type="button" class="btn btn-secondary ph-wi-edit requires-editor"><i class="fa-solid fa-pen"></i> Edit</button>
      <button type="button" class="ph-icon-btn ph-wi-close" aria-label="Close"><i class="fa-solid fa-xmark"></i></button>
    </div>
    <div class="ph-wi-track"></div>
    <div class="ph-wi-foot"><span class="ph-wi-pos"></span><div class="ph-wi-dots"></div></div>`;
  document.body.appendChild(root);
  return root;
}

export function stepCardHtml(step, index, total) {
  const text = evaluateInstructionText(step.description || '', {
    partSlots: step.part_slots,
    toolSlots: step.tool_slots,
    action: step.action,
    qty: step.quantity,
    receivingName: step.receiving_item
      ? (step.receiving_item.description ? `"${step.receiving_item.description}" (${step.receiving_item.part_number})` : step.receiving_item.part_number)
      : '',
  });
  const parts = stepParts(step);
  const tools = stepTools(step);
  const photos = (step.photo || []).filter(p => p && p.url);
  const line = (p) => `<li><span class="ph-qty">${escapeHtml(String(p.qty))}×</span> <b>${escapeHtml(p.pn)}</b>${p.length ? ` (${escapeHtml(p.length)})` : ''}<div class="ph-sub">${escapeHtml(p.desc)}</div></li>`;
  return `
    <article class="ph-wi-card" data-index="${index}" data-step-id="${escapeHtml(String(step.id ?? ''))}">
      <header class="ph-wi-card-head">
        <span class="ph-wi-step">Step ${index + 1} of ${total}</span>
        ${step.action ? `<span class="ph-chip">${escapeHtml(step.action)}</span>` : ''}
      </header>
      ${photos.length ? `<div class="ph-wi-photos">${photos.map((p, i) => `<button type="button" class="ph-wi-photo" data-photo="${i}"><img src="${escapeHtml(p.url)}" alt="Step ${index + 1} photo ${i + 1}" loading="lazy"></button>`).join('')}</div>` : ''}
      <p class="ph-wi-text">${escapeHtml(text || '')}</p>
      ${step.receiving_item ? `<p class="ph-sub">Onto <b>${escapeHtml(step.receiving_item.part_number || '')}</b> ${escapeHtml(step.receiving_item.description || '')}</p>` : ''}
      ${parts.length ? `<h4>Parts</h4><ul class="ph-wi-list">${parts.map(line).join('')}</ul>` : ''}
      ${tools.length ? `<h4>Tools</h4><ul class="ph-wi-list">${tools.map(line).join('')}</ul>` : ''}
    </article>`;
}

async function editStep(parentId, setIndex, stepId) {
  // The overlay's history entry becomes the item page, so Back returns to the list.
  // Changing the URL this way fires no hashchange, so the router does not run twice.
  closeAllOverlays({ keepHistory: true });
  try { history.replaceState(null, '', `#/item/${parentId}`); } catch { /* sandboxed */ }
  await showItemPage(parentId);
  await openAssemblyInstructionsView(parentId, setIndex);
  const step = currentInstructionSteps.find(s => String(s.id) === String(stepId));
  if (step) openInstructionStepModal(step);
}

export async function openInstructionCards(parentId, setIndex, title = '') {
  const el = ensureRoot();
  const track = el.querySelector('.ph-wi-track');
  const pos = el.querySelector('.ph-wi-pos');
  const dots = el.querySelector('.ph-wi-dots');
  el.querySelector('.ph-wi-title').textContent = `Instructions, set ${setIndex}`;
  el.querySelector('.ph-wi-sub').textContent = title;
  track.innerHTML = '<div class="ph-empty">Loading steps…</div>';
  pos.textContent = '';
  dots.innerHTML = '';

  const close = openOverlay(el, { onClose: () => { track.innerHTML = ''; } });
  el.querySelector('.ph-wi-close').onclick = close;

  let steps = [];
  try {
    const details = await fetchInstructionSetDetails(parentId, setIndex);
    steps = details.steps || [];
  } catch (err) {
    track.innerHTML = `<div class="ph-empty ph-error">Could not load the steps: ${escapeHtml(err.message)}</div>`;
    return;
  }
  if (steps.length === 0) {
    track.innerHTML = '<div class="ph-empty">This set has no steps yet.</div>';
    return;
  }
  track.innerHTML = steps.map((s, i) => stepCardHtml(s, i, steps.length)).join('');
  dots.innerHTML = steps.length <= 30 ? steps.map((_, i) => `<span class="ph-dot" data-i="${i}"></span>`).join('') : '';

  const current = () => Math.round(track.scrollLeft / Math.max(1, track.clientWidth));
  const update = () => {
    const i = Math.min(current(), steps.length - 1);
    pos.textContent = `Step ${i + 1} of ${steps.length}`;
    dots.querySelectorAll('.ph-dot').forEach((d, j) => d.classList.toggle('on', j === i));
  };
  track.onscroll = update;
  update();

  track.onclick = (e) => {
    const btn = e.target.closest('.ph-wi-photo');
    if (!btn) return;
    const card = btn.closest('.ph-wi-card');
    const step = steps[Number(card.dataset.index)];
    openGallery(step.photo || [], Number(btn.dataset.photo));
  };
  el.querySelector('.ph-wi-edit').onclick = () => {
    const step = steps[Math.min(current(), steps.length - 1)];
    editStep(parentId, setIndex, step && step.id);
  };
}
