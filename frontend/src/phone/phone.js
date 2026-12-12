// Phone layout of the BOM explorer: a search-first item list; tapping a row opens a drawer
// with the item's facts, photos, files, contents, where-used, production requirements and
// work instructions. Editing stays on desktop, apart from the instruction Edit button.
import {
  fetchInstructionSets, fetchItem, fetchProductionRequirements, fetchTopLevelItems, searchItems
} from '../api.js';
import { escapeHtml } from '../escape.js';
import { highlightText } from '../explorer/search.js';
import { DEFAULT_STATE_FILTER } from '../explorer/state.js';
import { oldRevBadgeHtml, tbdBadgeHtml } from '../explorer/tbd.js';
import { formatQty } from '../explorer/production-requirements.js';
import { openGallery } from './gallery.js';
import {
  DEFAULT_HIDDEN_STATES, filterItems, itemFacts, itemFiles, normalizeItem, PHONE_MEDIA_QUERY
} from './model.js';
import { openOverlay } from './overlay.js';
import { findStickerMatch, parseScan } from './qr.js';
import { openScanner } from './scanner.js';
import { openInstructionCards } from './wi-cards.js';
import './phone.css';

const STATES = ['Production Use', 'Engineering Use', 'Finish Stock (Use Up)', 'Unknown', 'EOL', 'Do Not Use (Discard)'];
const PAGE = 50;

const ui = {};
const view = {
  query: '',
  items: [],          // normalized rows from the last load (unfiltered)
  pinned: [],         // rows opened by a jump that the current list does not hold
  offset: 0,
  total: 0,
  hiddenStates: new Set(DEFAULT_HIDDEN_STATES),
  categories: new Set(),
  openId: null,
  loadToken: 0,
};

export function isPhoneMode() {
  return typeof window !== 'undefined' && !!window.matchMedia && window.matchMedia(PHONE_MEDIA_QUERY).matches;
}

// --------------------------------------------------------------- list

function rowHtml(item) {
  const q = view.query;
  return `
    <li class="ph-row${view.openId === item.id ? ' open' : ''}" data-id="${Number(item.id)}">
      <button type="button" class="ph-row-head" aria-expanded="${view.openId === item.id}">
        <span class="ph-row-desc">${highlightText(item.desc || 'No description', q)}</span>
        <span class="ph-row-meta">
          <span class="ph-pn">${highlightText(item.fullPn, q)}</span>
          ${item.state ? `<span class="ph-state" data-state="${escapeHtml(item.state)}">${escapeHtml(item.state)}</span>` : ''}
          ${tbdBadgeHtml(item.tbd)}${oldRevBadgeHtml(item.oldRev)}
        </span>
      </button>
      <div class="ph-drawer" ${view.openId === item.id ? '' : 'hidden'}></div>
    </li>`;
}

function visibleRows() {
  const listed = filterItems(view.items, { hiddenStates: [...view.hiddenStates], categories: view.categories });
  const ids = new Set(listed.map(i => i.id));
  return [...view.pinned.filter(p => !ids.has(p.id)), ...listed];
}

function renderList() {
  const rows = visibleRows();
  const hiddenCount = view.items.length - filterItems(view.items, { hiddenStates: [...view.hiddenStates], categories: view.categories }).length;
  if (rows.length === 0) {
    ui.list.innerHTML = `<li class="ph-empty">${view.query ? `Nothing found for “${escapeHtml(view.query)}”` : 'No items to show'}${hiddenCount ? `, ${hiddenCount} hidden by the filter` : ''}.</li>`;
  } else {
    ui.list.innerHTML = rows.map(rowHtml).join('');
  }
  ui.count.textContent = view.query
    ? `${rows.length} result${rows.length === 1 ? '' : 's'}${hiddenCount ? ` (${hiddenCount} hidden by the filter)` : ''}`
    : `Top-level items${view.total ? `, ${Math.min(view.offset, view.total)} of ${view.total}` : ''}`;
  ui.more.hidden = !!view.query || view.offset >= view.total;
  const filterCount = view.categories.size + [...view.hiddenStates].filter(s => !DEFAULT_HIDDEN_STATES.includes(s)).length
    + DEFAULT_HIDDEN_STATES.filter(s => !view.hiddenStates.has(s)).length;
  ui.filterBadge.textContent = filterCount ? String(filterCount) : '';
  ui.filterBadge.hidden = !filterCount;
  if (view.openId !== null) {
    const li = ui.list.querySelector(`.ph-row[data-id="${view.openId}"]`);
    if (li) loadDrawer(li, view.openId); else view.openId = null;
  }
}

function note(text) {
  ui.note.textContent = text || '';
  ui.note.hidden = !text;
}

async function loadDefault(reset = true) {
  const token = ++view.loadToken;
  if (reset) {
    view.query = '';
    view.items = [];
    view.offset = 0;
    view.openId = null;
    ui.list.innerHTML = '<li class="ph-empty">Loading…</li>';
  }
  try {
    const data = await fetchTopLevelItems(DEFAULT_STATE_FILTER, view.offset, PAGE);
    if (token !== view.loadToken) return;
    const rows = (data.items || []).map(normalizeItem).filter(Boolean);
    view.items = [...view.items, ...rows];
    view.offset += rows.length;
    view.total = data.total || view.items.length;
    renderList();
  } catch (err) {
    if (token !== view.loadToken) return;
    ui.list.innerHTML = `<li class="ph-empty ph-error">Could not load items: ${escapeHtml(err.message)}</li>`;
  }
}

export async function runSearch(query) {
  const q = String(query || '').trim();
  ui.search.value = q;
  view.pinned = [];
  if (!q) { note(''); return loadDefault(true); }
  const token = ++view.loadToken;
  view.query = q;
  view.openId = null;
  ui.list.innerHTML = '<li class="ph-empty">Searching…</li>';
  try {
    const rows = (await searchItems(q, 200)).map(normalizeItem).filter(Boolean);
    if (token !== view.loadToken) return [];
    view.items = rows;
    view.total = rows.length;
    renderList();
    return rows;
  } catch (err) {
    if (token !== view.loadToken) return [];
    ui.list.innerHTML = `<li class="ph-empty ph-error">Search failed: ${escapeHtml(err.message)}</li>`;
    return [];
  }
}

// Open one item's drawer; adds the item on top of the list when the list does not hold it.
export async function openItem(id, rowData = null) {
  let li = ui.list.querySelector(`.ph-row[data-id="${Number(id)}"]`);
  if (!li) {
    let row = rowData;
    if (!row) {
      try { row = normalizeItem(await fetchItem(id)); } catch (err) { note(`Could not open the item: ${err.message}`); return; }
    }
    view.pinned = [row, ...view.pinned.filter(p => p.id !== row.id)];
    view.openId = null;
    renderList();
    li = ui.list.querySelector(`.ph-row[data-id="${Number(id)}"]`);
  }
  if (!li) return;
  if (view.openId !== Number(id)) toggleRow(li);
  if (li.scrollIntoView) li.scrollIntoView({ block: 'start', behavior: 'smooth' });
}

function toggleRow(li) {
  const id = Number(li.dataset.id);
  const wasOpen = view.openId === id;
  ui.list.querySelectorAll('.ph-row.open').forEach(r => {
    r.classList.remove('open');
    r.querySelector('.ph-row-head').setAttribute('aria-expanded', 'false');
    const d = r.querySelector('.ph-drawer');
    d.hidden = true;
    d.innerHTML = '';
  });
  view.openId = wasOpen ? null : id;
  if (wasOpen) return;
  li.classList.add('open');
  li.querySelector('.ph-row-head').setAttribute('aria-expanded', 'true');
  loadDrawer(li, id);
}

// --------------------------------------------------------------- drawer

function relationList(rels, emptyText) {
  if (!rels || rels.length === 0) return `<p class="ph-sub">${emptyText}</p>`;
  return `<ul class="ph-rel-list">${rels.map(r => `
    <li><button type="button" class="ph-rel" data-jump="${Number(r.id)}">
      <span class="ph-qty">${escapeHtml(r.amount_label || (r.quantity ? `${r.quantity}×` : ''))}</span>
      <span><b>${escapeHtml(r.part_number || '')}${r.revision ? ` Rev.${escapeHtml(r.revision)}` : ''}</b>
      <span class="ph-sub">${escapeHtml(r.description || '')}</span></span>
    </button></li>`).join('')}</ul>`;
}

function productionHtml(data) {
  if (!data) return '<p class="ph-sub">Not available.</p>';
  const rows = Array.isArray(data.rows) ? data.rows : [];
  const uom = data.uom ? ` ${escapeHtml(data.uom)}` : '';
  if (rows.length === 0) {
    return `<p class="ph-sub">${data.target_count ? 'None of the production targets uses this item.' : 'No production targets are set yet.'}</p>`;
  }
  return `<ul class="ph-prod-list">${rows.map(r => `
      <li><button type="button" class="ph-rel" data-jump="${Number(r.target_id)}">
        <span><b>${escapeHtml(r.target_full_pn || '')}</b><span class="ph-sub">${formatQty(r.target_quantity)} × ${formatQty(r.per_unit)}${uom}</span></span>
        <span class="ph-req">${formatQty(r.required)}${uom}</span>
      </button></li>`).join('')}
      <li class="ph-prod-total"><span>Total required</span><span class="ph-req">${formatQty(data.total_required)}${uom}</span></li>
    </ul>${data.stale || data.status === 'running' ? '<p class="ph-sub">Recalculating; numbers may be a little old.</p>' : ''}`;
}

function section(title, count, body, open = false) {
  return `<details class="ph-section"${open ? ' open' : ''}><summary>${escapeHtml(title)}${count !== null ? ` <span class="ph-count">${count}</span>` : ''}</summary>${body}</details>`;
}

async function loadDrawer(li, id) {
  const drawer = li.querySelector('.ph-drawer');
  drawer.hidden = false;
  drawer.innerHTML = '<p class="ph-sub ph-loading">Loading…</p>';
  const [itemR, prodR, setsR] = await Promise.allSettled([
    fetchItem(id), fetchProductionRequirements(id), fetchInstructionSets(id),
  ]);
  if (view.openId !== id || !li.isConnected) return;
  if (itemR.status !== 'fulfilled') {
    drawer.innerHTML = `<p class="ph-error">Could not load the item: ${escapeHtml(itemR.reason && itemR.reason.message)}</p>`;
    return;
  }
  const item = itemR.value;
  const { images, datasheets } = itemFiles(item);
  const facts = itemFacts(item);
  const sets = setsR.status === 'fulfilled' && Array.isArray(setsR.value) ? setsR.value : [];
  const contained = item.contained_items || [];
  const containing = item.containing_items || [];
  const title = `${item['Full PN'] || item['Part Number'] || ''} ${item['Item description'] || ''}`.trim();

  drawer.innerHTML = `
    ${images.length ? `<div class="ph-photos">${images.map((img, i) => `<button type="button" class="ph-photo" data-photo="${i}"><img src="${escapeHtml(img.url)}" alt="Photo ${i + 1}" loading="lazy"></button>`).join('')}</div>` : ''}
    ${facts.length ? `<dl class="ph-facts">${facts.map(([k, v]) => `<dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v)}</dd>`).join('')}</dl>` : ''}
    ${datasheets.length ? `<div class="ph-files">${datasheets.map(d => `<a class="ph-file" href="${escapeHtml(d.url)}" target="_blank" rel="noopener"><i class="fa-solid fa-file-pdf"></i> ${escapeHtml(d.visible_name || d.name || 'Datasheet')}</a>`).join('')}</div>` : ''}
    ${sets.length ? `<div class="ph-sets">${sets.map(s => `<button type="button" class="btn btn-secondary ph-set" data-set="${Number(s.set_index)}"><i class="fa-solid fa-list-check"></i> Instructions, set ${Number(s.set_index)} <span class="ph-sub">${Number(s.step_count) || 0} steps</span></button>`).join('')}</div>` : ''}
    ${section('Contains', contained.length, relationList(contained, 'No contained items.'))}
    ${section('Used in', containing.length, relationList(containing, 'Not used in any assembly.'))}
    ${section('Production requirements', null, productionHtml(prodR.status === 'fulfilled' ? prodR.value : null))}
    <a class="ph-full-link" href="#/item/${Number(id)}">Open the full item page <i class="fa-solid fa-arrow-right"></i></a>`;

  drawer.onclick = (e) => {
    const photo = e.target.closest('.ph-photo');
    if (photo) { openGallery(images, Number(photo.dataset.photo)); return; }
    const jump = e.target.closest('[data-jump]');
    if (jump) { openItem(Number(jump.dataset.jump)); return; }
    const set = e.target.closest('.ph-set');
    if (set) openInstructionCards(id, Number(set.dataset.set), title);
  };
}

// --------------------------------------------------------------- filter sheet

function openFilterSheet() {
  const sheet = ui.filterSheet;
  const cats = [...new Set(view.items.map(i => i.category).filter(Boolean))].sort();
  sheet.querySelector('.ph-filter-states').innerHTML = STATES.map(s => `
    <label class="ph-check"><input type="checkbox" value="${escapeHtml(s)}" ${view.hiddenStates.has(s) ? '' : 'checked'}> ${escapeHtml(s)}</label>`).join('');
  sheet.querySelector('.ph-filter-cats').innerHTML = cats.length
    ? cats.map(c => `<label class="ph-chip-check"><input type="checkbox" value="${escapeHtml(c)}" ${view.categories.has(c) ? 'checked' : ''}> ${escapeHtml(c)}</label>`).join('')
    : '<p class="ph-sub">Categories show once items are listed.</p>';
  const close = openOverlay(sheet);
  sheet.querySelector('.ph-filter-close').onclick = close;
  sheet.querySelector('.ph-filter-apply').onclick = () => {
    view.hiddenStates = new Set([...sheet.querySelectorAll('.ph-filter-states input')].filter(i => !i.checked).map(i => i.value));
    view.categories = new Set([...sheet.querySelectorAll('.ph-filter-cats input')].filter(i => i.checked).map(i => i.value));
    close();
    renderList();
  };
  sheet.querySelector('.ph-filter-reset').onclick = () => {
    view.hiddenStates = new Set(DEFAULT_HIDDEN_STATES);
    view.categories = new Set();
    close();
    renderList();
  };
}

// --------------------------------------------------------------- scanning

export async function handleScan(raw) {
  const scan = parseScan(raw);
  note('');
  if (!scan) return;
  if (scan.kind === 'item') { openItem(scan.id); return; }
  if (scan.kind === 'sw') {
    note(`Software build label, commit ${scan.short}. Software builds are not BOM items.`);
    return;
  }
  if (scan.kind === 'text') { runSearch(scan.text); return; }
  const rows = await runSearch(scan.pn);
  ui.search.value = scan.fullPn;
  const match = findStickerMatch(rows, scan);
  if (match) {
    openItem(match.id, match);
  } else if (rows.some(r => r.pn === scan.pn)) {
    note(scan.rev ? `${scan.fullPn} is not in the BOM Tool. Showing the revisions of ${scan.pn}.` : `Several revisions of ${scan.pn}; pick one.`);
  } else {
    note(`${scan.fullPn} is not in the BOM Tool.`);
  }
}

// --------------------------------------------------------------- setup

function build(container) {
  container.innerHTML = `
    <div class="ph-bar">
      <form class="ph-search" role="search">
        <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i>
        <input type="search" id="ph-search" placeholder="Search PN, description, MPN" autocomplete="off" enterkeyhint="search" aria-label="Search items">
      </form>
      <button type="button" class="ph-icon-btn" id="ph-scan" aria-label="Scan a sticker"><i class="fa-solid fa-qrcode"></i></button>
      <button type="button" class="ph-icon-btn" id="ph-filter" aria-label="Filter"><i class="fa-solid fa-filter"></i><span class="ph-badge" hidden></span></button>
    </div>
    <p class="ph-note" hidden></p>
    <p class="ph-list-count"></p>
    <ul class="ph-list" id="ph-list"></ul>
    <button type="button" class="btn btn-secondary ph-more" hidden>Load more</button>
    <div class="ph-sheet ph-filter-sheet" hidden role="dialog" aria-label="Filter">
      <div class="ph-sheet-top"><div class="ph-sheet-title">Filter</div>
        <button type="button" class="ph-icon-btn ph-filter-close" aria-label="Close"><i class="fa-solid fa-xmark"></i></button></div>
      <div class="ph-sheet-body">
        <h4>States shown</h4><div class="ph-filter-states"></div>
        <h4>Categories (none ticked = all)</h4><div class="ph-filter-cats"></div>
      </div>
      <div class="ph-sheet-foot">
        <button type="button" class="btn btn-secondary ph-filter-reset">Reset</button>
        <button type="button" class="btn btn-primary ph-filter-apply">Show items</button>
      </div>
    </div>`;
  ui.search = container.querySelector('#ph-search');
  ui.list = container.querySelector('#ph-list');
  ui.note = container.querySelector('.ph-note');
  ui.count = container.querySelector('.ph-list-count');
  ui.more = container.querySelector('.ph-more');
  ui.filterBadge = container.querySelector('#ph-filter .ph-badge');
  ui.filterSheet = container.querySelector('.ph-filter-sheet');
  // Overlays sit on <body> so nothing in the page clips them.
  document.body.appendChild(ui.filterSheet);

  container.querySelector('.ph-search').addEventListener('submit', (e) => {
    e.preventDefault();
    ui.search.blur();
    note('');
    runSearch(ui.search.value);
  });
  ui.search.addEventListener('search', () => { if (!ui.search.value) runSearch(''); });
  container.querySelector('#ph-scan').addEventListener('click', () => openScanner(handleScan));
  container.querySelector('#ph-filter').addEventListener('click', openFilterSheet);
  ui.more.addEventListener('click', () => loadDefault(false));
  ui.list.addEventListener('click', (e) => {
    const head = e.target.closest('.ph-row-head');
    if (head) toggleRow(head.closest('.ph-row'));
  });
}

let started = false;
let modeListeners = [];

// Called when the explorer page shows. Loads the list once.
export function showPhoneExplorer() {
  if (!ui.list) return;
  if (!started) {
    started = true;
    loadDefault(true);
  }
}

export function onPhoneModeChange(fn) { modeListeners.push(fn); }

export function initPhone(doc = document) {
  const container = doc.getElementById('phone-view');
  if (!container) return;
  build(container);
  const apply = () => {
    const on = isPhoneMode();
    doc.documentElement.classList.toggle('phone', on);
    // The search bar sticks right under the (sticky) header.
    const header = doc.querySelector('.app-header');
    if (header) doc.documentElement.style.setProperty('--ph-header-h', `${header.offsetHeight}px`);
    modeListeners.forEach(fn => fn(on));
  };
  apply();
  if (window.matchMedia) {
    const mq = window.matchMedia(PHONE_MEDIA_QUERY);
    if (mq.addEventListener) mq.addEventListener('change', apply);
  }
  window.addEventListener('resize', () => {
    const header = doc.querySelector('.app-header');
    if (header) doc.documentElement.style.setProperty('--ph-header-h', `${header.offsetHeight}px`);
  });
}

// Test hook.
export function _resetPhoneForTests() {
  started = false;
  modeListeners = [];
  view.query = ''; view.items = []; view.pinned = []; view.offset = 0; view.total = 0;
  view.hiddenStates = new Set(DEFAULT_HIDDEN_STATES); view.categories = new Set(); view.openId = null;
  Object.keys(ui).forEach(k => delete ui[k]);
}
