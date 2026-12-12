import { searchItems } from '../api.js';
import { escapeHtml } from '../escape.js';
import { getFullPn } from './assembly-modal.js';
import {
  _pickerLastSearchResults, _pickerSearchDebounceTimer, btnAddActionItem, btnAddToolItem, btnCancelItemPicker, btnClearItemPicker,
  btnCloseItemPicker, itemPickerModal, itemPickerTargetSelectId, pickerItemsList, pickerSearchInput, set_pickerLastSearchResults,
  set_pickerSearchDebounceTimer, setItemPickerTargetSelectId
} from './dom.js';
import { compareItemsWithDirectMatchPriority } from './filters.js';
import { highlightText } from './search.js';
import {
  allItems, currentActionItems, currentInstructionComparison, currentParentItemDetails, currentToolSlots
} from './state.js';
import { renderActionItemsList, renderToolsList, updateStepTextPreview } from './wi-editor.js';
// Item picker: the searchable item chooser used by the WI editor.

export function setPickerValue(targetSelectId, itemId) {
  const selectElem = document.getElementById(targetSelectId);
  const displayElem = document.getElementById(`${targetSelectId}-display`);
  
  if (selectElem) {
    selectElem.value = itemId || '';
    selectElem.dispatchEvent(new Event('change'));
  }
  
  if (displayElem) {
    if (itemId) {
      const item = allItems.find(i => i.id == itemId);
      if (item) {
        const fullPn = getFullPn(item);
        const desc = item["Item description"] || item["Description"] || '';
        displayElem.value = `${fullPn} - ${desc}`;
      } else {
        displayElem.value = `ID: ${itemId}`;
      }
    } else {
      displayElem.value = '';
    }
  }
}

export function initItemPicker() {
  document.querySelectorAll('.btn-choose-item, .item-display-trigger').forEach(btn => {
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      const targetSelectId = btn.getAttribute('data-target');
      openItemPicker(targetSelectId);
    });
  });

  if (btnAddActionItem) {
    btnAddActionItem.addEventListener('click', (e) => {
      e.preventDefault();
      openItemPicker('add-action-item-slot');
    });
  }

  if (btnAddToolItem) {
    btnAddToolItem.addEventListener('click', (e) => {
      e.preventDefault();
      openItemPicker('add-tool-item-slot');
    });
  }

  if (btnCloseItemPicker) {
    btnCloseItemPicker.addEventListener('click', closeItemPicker);
  }
  if (btnCancelItemPicker) {
    btnCancelItemPicker.addEventListener('click', closeItemPicker);
  }

  if (btnClearItemPicker) {
    btnClearItemPicker.addEventListener('click', (e) => {
      e.preventDefault();
      if (itemPickerTargetSelectId) {
        if (itemPickerTargetSelectId !== 'add-action-item' && 
            itemPickerTargetSelectId !== 'add-action-item-slot' &&
            itemPickerTargetSelectId !== 'add-tool-item-slot') {
          setPickerValue(itemPickerTargetSelectId, null);
        }
      }
      closeItemPicker();
      updateStepTextPreview();
    });
  }

  if (pickerSearchInput) {
    pickerSearchInput.addEventListener('input', () => {
      const query = pickerSearchInput.value.trim();
      clearTimeout(_pickerSearchDebounceTimer);

      if (query.length < 3) {
        _renderPickerPrompt(query.length === 0
          ? 'Type at least 3 characters to search...'
          : `Type ${3 - query.length} more character${3 - query.length > 1 ? 's' : ''}...`);
        return;
      }

      _renderPickerPrompt('Searching Baserow...');
      set_pickerSearchDebounceTimer(setTimeout(() => {
        _doPickerSearch(query);
      }, 300));
    });
  }
}

export async function openItemPicker(targetSelectId) {
  setItemPickerTargetSelectId(targetSelectId);

  if (pickerSearchInput) {
    pickerSearchInput.value = '';
  }

  const pickerChildrenGrid = document.getElementById('picker-children-grid');
  if (pickerChildrenGrid) {
    pickerChildrenGrid.innerHTML = '';
    let availableItems = [];
    if (currentInstructionComparison && currentInstructionComparison.length > 0) {
      availableItems = currentInstructionComparison.filter(c => c.in_hierarchy !== false);
    } else if (currentParentItemDetails && currentParentItemDetails.contained_items) {
      availableItems = currentParentItemDetails.contained_items;
    }

    if (availableItems.length === 0) {
      pickerChildrenGrid.innerHTML = '<div style="color: var(--text-secondary); font-size: 0.85rem; padding: 0.5rem; grid-column: 1 / -1; text-align: center;">No assembly items available.</div>';
    } else {
      availableItems.forEach(child => {
        const card = document.createElement('div');
        card.className = 'picker-child-card';

        const itemId = child.item_id !== undefined ? child.item_id : child.id;
        const fullPn = child.part_number || getFullPn(child) || `Item #${itemId}`;
        const desc = child.description || child["Item description"] || 'No description';

        let imgUrl = child.image_url || '';
        if (!imgUrl) {
          const imgList = child.Image || child.image || [];
          if (Array.isArray(imgList) && imgList.length > 0) {
            imgUrl = imgList[0].url || '';
          }
        }

        let lengthPill = '';
        if (child.required_length > 0 || (child.uom_symbol && child.uom_symbol.toLowerCase() !== 'pcs')) {
          const uom = child.uom_symbol || 'mm';
          const len = child.required_length || 0;
          lengthPill = `<span class="picker-card-length-pill" style="position: absolute; bottom: 4px; right: 4px; background: rgba(0,0,0,0.65); color: #fff; font-size: 0.65rem; padding: 1px 5px; border-radius: 999px; pointer-events: none;">${escapeHtml(len)}${escapeHtml(uom)}</span>`;
        }

        card.innerHTML = `
          <div style="position: relative; width: 100%;">
            ${imgUrl ? `<img src="${escapeHtml(imgUrl)}" alt="${escapeHtml(fullPn)}" style="display: block; width: 100%;" />` : `<div style="width: 100%; height: 60px; background: rgba(255,255,255,0.05); display: flex; align-items: center; justify-content: center; border-radius: 4px; color: var(--text-secondary); font-size: 1.25rem;"><i class="fa-solid fa-cube"></i></div>`}
            ${lengthPill}
          </div>
          <div class="card-pn" title="${escapeHtml(fullPn)}">${escapeHtml(fullPn)}</div>
          <div class="card-desc" title="${escapeHtml(desc)}">${escapeHtml(desc)}</div>
        `;

        card.addEventListener('click', () => {
          selectItemInPicker(itemId, {
            edgeId: child.edge_id,
            length: child.required_length,
            uom: child.uom_symbol,
            uom_symbol: child.uom_symbol,
            amount_label: child.amount_label
          });
        });

        pickerChildrenGrid.appendChild(card);
      });
    }
  }

  // Show prompt — no automatic full BOM load
  _renderPickerPrompt('Type at least 3 characters to search...');

  if (itemPickerModal) {
    itemPickerModal.style.display = 'flex';
    itemPickerModal.classList.add('open');
    if (pickerSearchInput) pickerSearchInput.focus();
  }
}

export function _renderPickerPrompt(message) {
  if (!pickerItemsList) return;
  pickerItemsList.innerHTML = `<div style="color: var(--text-secondary); text-align: center; padding: 0.75rem; font-style: italic; font-size: 0.85rem;">${escapeHtml(message)}</div>`;
}

export async function _doPickerSearch(query) {
  if (!pickerItemsList) return;
  try {
    const items = await searchItems(query, 200);
    set_pickerLastSearchResults(items);
    _renderPickerItems(items, query);
  } catch (err) {
    pickerItemsList.innerHTML = `<div style="color: var(--color-danger); text-align: center; padding: 0.5rem; font-size: 0.85rem;">Search failed: ${escapeHtml(err.message)}</div>`;
  }
}

export function _renderPickerItems(items, query = '') {
  if (!pickerItemsList) return;
  pickerItemsList.innerHTML = '';

  if (items.length === 0) {
    pickerItemsList.innerHTML = '<div style="color: var(--text-secondary); text-align: center; padding: 0.5rem;">No matching items found.</div>';
    return;
  }

  const sortedItems = [...items].sort((a, b) => compareItemsWithDirectMatchPriority(a, b, query));

  sortedItems.forEach(item => {
    const row = document.createElement('div');
    row.style.display = 'flex';
    row.style.justifyContent = 'space-between';
    row.style.alignItems = 'center';
    row.style.padding = '0.4rem 0.6rem';
    row.style.borderBottom = '1px solid var(--card-border)';
    row.style.gap = '0.5rem';

    const textSpan = document.createElement('span');
    textSpan.style.fontSize = '0.85rem';
    textSpan.style.color = 'var(--text-primary)';
    textSpan.style.whiteSpace = 'nowrap';
    textSpan.style.overflow = 'hidden';
    textSpan.style.textOverflow = 'ellipsis';
    textSpan.style.flex = '1';

    const fullPn = getFullPn(item);
    const desc = item["Item description"] || item["Description"] || '';
    textSpan.innerHTML = highlightText(`${fullPn} - ${desc}`, query);
    textSpan.title = `${fullPn} - ${desc}`;

    const selectBtn = document.createElement('button');
    selectBtn.type = 'button';
    selectBtn.className = 'btn btn-primary btn-sm';
    selectBtn.style.padding = '0.2rem 0.5rem';
    selectBtn.textContent = 'Select';
    selectBtn.addEventListener('click', () => {
      selectItemInPicker(item.id);
    });

    row.appendChild(textSpan);
    row.appendChild(selectBtn);
    pickerItemsList.appendChild(row);
  });

  if (items.length >= 200) {
    const note = document.createElement('div');
    note.style.fontSize = '0.75rem';
    note.style.color = 'var(--text-secondary)';
    note.style.textAlign = 'center';
    note.style.padding = '0.3rem';
    note.textContent = 'Showing up to 200 results. Refine your search for more specific results.';
    pickerItemsList.appendChild(note);
  }
}

export function closeItemPicker() {
  if (itemPickerModal) {
    itemPickerModal.style.display = 'none';
    itemPickerModal.classList.remove('open');
  }
  clearTimeout(_pickerSearchDebounceTimer);
}

export function selectItemInPicker(itemId, edgeMeta = null) {
  if (itemPickerTargetSelectId) {
    const compPool = (currentInstructionComparison || []).map(c => ({
      id: c.item_id !== undefined ? c.item_id : c.id,
      'Part Number': c.part_number,
      'Item description': c.description,
      'Full PN': c.part_number
    }));
    const pool = [...compPool, ...allItems, ..._pickerLastSearchResults];
    const found = pool.find(i => i.id == itemId);
    const itemData = found ? {
      id: found.id,
      part_number: found['Full PN'] || getFullPn(found) || found['Part Number'] || `Item #${found.id}`,
      description: found["Item description"] || found["Description"] || ''
    } : {
      id: itemId,
      part_number: `Item #${itemId}`,
      description: ''
    };

    if (itemPickerTargetSelectId === 'add-action-item' || itemPickerTargetSelectId === 'add-action-item-slot') {
      const edgeData = edgeMeta ? {
        edge_id: edgeMeta.edgeId,
        length: edgeMeta.length || 0,
        uom: edgeMeta.uom || edgeMeta.uom_symbol || '',
        uom_symbol: edgeMeta.uom_symbol || edgeMeta.uom || '',
        amount_label: edgeMeta.amount_label || ''
      } : {};
      currentActionItems.push({
        ...itemData,
        ...edgeData,
        quantity: 1,
        toll: true
      });
      renderActionItemsList();
      updateStepTextPreview();
    } else if (itemPickerTargetSelectId.startsWith('fill-action-item-slot-')) {
      const slotIdx = parseInt(itemPickerTargetSelectId.split('-').pop(), 10);
      if (!isNaN(slotIdx) && currentActionItems[slotIdx]) {
        const edgeData = edgeMeta ? {
          edge_id: edgeMeta.edgeId,
          length: edgeMeta.length || 0,
          uom: edgeMeta.uom || edgeMeta.uom_symbol || '',
          uom_symbol: edgeMeta.uom_symbol || edgeMeta.uom || '',
          amount_label: edgeMeta.amount_label || ''
        } : {};
        currentActionItems[slotIdx] = {
          ...currentActionItems[slotIdx],
          ...itemData,
          ...edgeData,
          quantity: currentActionItems[slotIdx].quantity || 1,
          toll: true
        };
        renderActionItemsList();
        updateStepTextPreview();
      }
    } else if (itemPickerTargetSelectId === 'add-tool-item' || itemPickerTargetSelectId === 'add-tool-item-slot') {
      currentToolSlots.push({
        ...itemData,
        quantity: 1
      });
      renderToolsList();
      updateStepTextPreview();
    } else if (itemPickerTargetSelectId.startsWith('fill-tool-item-slot-')) {
      const slotIdx = parseInt(itemPickerTargetSelectId.split('-').pop(), 10);
      if (!isNaN(slotIdx) && currentToolSlots[slotIdx]) {
        currentToolSlots[slotIdx] = {
          ...currentToolSlots[slotIdx],
          ...itemData,
          quantity: 1
        };
        renderToolsList();
        updateStepTextPreview();
      }
    } else {
      if (found) {
        setPickerValue(itemPickerTargetSelectId, found.id);
        const displayElem = document.getElementById(`${itemPickerTargetSelectId}-display`);
        if (displayElem) {
          const fullPn = getFullPn(found);
          const desc = found["Item description"] || found["Description"] || '';
          displayElem.value = desc ? `${fullPn} - ${desc}` : fullPn;
        }
      } else {
        const selectElem = document.getElementById(itemPickerTargetSelectId);
        if (selectElem) {
          selectElem.value = itemId;
          selectElem.dispatchEvent(new Event('change'));
        }
      }
    }
  }
  closeItemPicker();
}
