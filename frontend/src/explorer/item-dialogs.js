import { createItem, duplicateItem, recategorizeItem } from '../api.js';
import { ensureAllItemsLoaded, ensureRulesLoaded } from './data.js';
import {
  btnConfirmCreateItem, btnConfirmDuplicateItem, createItemCategory, createItemDescription, createItemModal, duplicateItemCategory,
  duplicateItemDescription, duplicateItemModal, duplicateOptChildren, duplicateOptInstructions, duplicateOptParents, duplicateOptPhotos,
  inputDescription, inputTargetBuildQty, inventoryReportModal, itemPartNumber, setInventoryReportModal
} from './dom.js';
import { allItems, categoryRules, currentItemId, setIsFlatItemsLoaded } from './state.js';
import { showToast, withBusy } from './ui.js';
// Item dialogs: create, duplicate, recategorize and the inventory report.

// Create Item Dialog Logic
export async function openCreateItemModal() {
  if (!createItemModal) return;
  if (createItemDescription) createItemDescription.value = '';
  
  await ensureRulesLoaded();
  
  if (createItemCategory) {
    createItemCategory.innerHTML = '';
    const categories = Object.entries(categoryRules)
      .map(([prefix, rule]) => ({ prefix, name: rule.name || 'Unknown' }))
      .sort((a, b) => a.prefix.localeCompare(b.prefix, undefined, { numeric: true }));
      
    categories.forEach(cat => {
      const opt = document.createElement('option');
      opt.value = cat.prefix;
      opt.textContent = `${cat.prefix} - ${cat.name}`;
      createItemCategory.appendChild(opt);
    });
  }
  
  if (btnConfirmCreateItem) btnConfirmCreateItem.disabled = false;
  
  createItemModal.style.display = 'flex';
  createItemModal.offsetHeight;
  createItemModal.classList.add('open');
  if (createItemDescription) createItemDescription.focus();
}

export function closeCreateItemModal() {
  if (!createItemModal) return;
  createItemModal.classList.remove('open');
  setTimeout(() => { createItemModal.style.display = 'none'; }, 300);
}

export async function handleConfirmCreateItem() {
  if (!createItemCategory || !createItemDescription) return;
  const prefix = createItemCategory.value;
  const description = createItemDescription.value.trim();

  if (!description) {
    showToast('Description is required.', 'error');
    if (createItemDescription) createItemDescription.focus();
    return;
  }

  await withBusy(btnConfirmCreateItem, async () => {
    try {
      const newItem = await createItem(prefix, description);
      if (newItem && newItem.id) {
        const idx = allItems.findIndex(i => i.id === newItem.id);
        if (idx >= 0) allItems[idx] = newItem;
        else allItems.push(newItem);
      }
      showToast('Item created successfully!');
      closeCreateItemModal();
      window.location.hash = `#/item/${newItem.id}`;
    } catch (err) {
      showToast(`Failed to create item: ${err.message}`, 'error');
    }
  }, '<i class="fa-solid fa-spinner fa-spin"></i> Creating...');
}

export async function openDuplicateItemModal() {
  if (!duplicateItemModal) return;
  if (!currentItemId) return;

  await ensureRulesLoaded();

  // Prefill fields
  const sourcePartNumber = itemPartNumber ? itemPartNumber.textContent.trim() : '';
  const sourcePrefix = sourcePartNumber ? sourcePartNumber.substring(0, 2) : '';
  const sourceDesc = inputDescription ? inputDescription.value.trim() : '';

  if (duplicateItemDescription) {
    duplicateItemDescription.value = sourceDesc ? `${sourceDesc} - copy` : '';
  }

  if (duplicateItemCategory) {
    duplicateItemCategory.innerHTML = '';
    const categories = Object.entries(categoryRules)
      .map(([prefix, rule]) => ({ prefix, name: rule.name || 'Unknown' }))
      .sort((a, b) => a.prefix.localeCompare(b.prefix, undefined, { numeric: true }));
      
    categories.forEach(cat => {
      const opt = document.createElement('option');
      opt.value = cat.prefix;
      opt.textContent = `${cat.prefix} - ${cat.name}`;
      if (cat.prefix === sourcePrefix) {
        opt.selected = true;
      }
      duplicateItemCategory.appendChild(opt);
    });
  }

  if (duplicateOptParents) duplicateOptParents.checked = true;
  if (duplicateOptChildren) duplicateOptChildren.checked = true;
  if (duplicateOptInstructions) duplicateOptInstructions.checked = true;
  if (duplicateOptPhotos) duplicateOptPhotos.checked = true;

  if (btnConfirmDuplicateItem) btnConfirmDuplicateItem.disabled = false;

  duplicateItemModal.style.display = 'flex';
  duplicateItemModal.offsetHeight;
  duplicateItemModal.classList.add('open');
  if (duplicateItemDescription) duplicateItemDescription.focus();
}

export function closeDuplicateItemModal() {
  if (!duplicateItemModal) return;
  duplicateItemModal.classList.remove('open');
  setTimeout(() => { duplicateItemModal.style.display = 'none'; }, 300);
}

export function openInventoryReportModal() {
  if (!inventoryReportModal) {
    setInventoryReportModal(document.getElementById('inventory-report-modal'));
  }
  if (!inventoryReportModal) return;
  if (inputTargetBuildQty) inputTargetBuildQty.value = '1';
  inventoryReportModal.style.display = 'flex';
  inventoryReportModal.offsetHeight;
  inventoryReportModal.classList.add('open');
  if (inputTargetBuildQty) {
    inputTargetBuildQty.focus();
    inputTargetBuildQty.select();
  }
}

export function closeInventoryReportModal() {
  if (!inventoryReportModal) {
    setInventoryReportModal(document.getElementById('inventory-report-modal'));
  }
  if (!inventoryReportModal) return;
  inventoryReportModal.classList.remove('open');
  setTimeout(() => {
    if (inventoryReportModal && !inventoryReportModal.classList.contains('open')) {
      inventoryReportModal.style.display = 'none';
    }
  }, 300);
}

export async function handleConfirmDuplicateItem() {
  if (!duplicateItemCategory || !duplicateItemDescription || !currentItemId) return;
  const prefix = duplicateItemCategory.value;
  const description = duplicateItemDescription.value.trim();

  if (!description) {
    showToast('Description is required.', 'error');
    if (duplicateItemDescription) duplicateItemDescription.focus();
    return;
  }

  const options = {
    duplicate_parents: duplicateOptParents ? duplicateOptParents.checked : true,
    duplicate_children: duplicateOptChildren ? duplicateOptChildren.checked : true,
    duplicate_instructions: duplicateOptInstructions ? duplicateOptInstructions.checked : true,
    duplicate_photos: duplicateOptPhotos ? duplicateOptPhotos.checked : true
  };

  await withBusy(btnConfirmDuplicateItem, async () => {
    try {
      const newItem = await duplicateItem(currentItemId, prefix, description, options);
      if (newItem && newItem.id) {
        const idx = allItems.findIndex(i => i.id === newItem.id);
        if (idx >= 0) allItems[idx] = newItem;
        else allItems.push(newItem);
      }
      showToast('Item duplicated successfully!');
      closeDuplicateItemModal();
      window.location.hash = `#/item/${newItem.id}`;
    } catch (err) {
      showToast(`Failed to duplicate item: ${err.message}`, 'error');
    }
  }, '<i class="fa-solid fa-spinner fa-spin"></i> Duplicating...');
}

// Recategorize Item Dialog Logic
export async function openRecategorizeModal() {
  const modal = document.getElementById('recategorize-modal');
  if (!modal) return;

  await Promise.all([
    ensureRulesLoaded(),
    ensureAllItemsLoaded()
  ]);

  const catSelect = document.getElementById('recategorize-category');
  if (catSelect) {
    catSelect.innerHTML = '';
    const categories = Object.entries(categoryRules)
      .map(([prefix, rule]) => ({ prefix, name: rule.name || 'Unknown' }))
      .sort((a, b) => a.prefix.localeCompare(b.prefix, undefined, { numeric: true }));

    categories.forEach(cat => {
      const opt = document.createElement('option');
      opt.value = cat.prefix;
      opt.textContent = `${cat.prefix} - ${cat.name}`;
      catSelect.appendChild(opt);
    });
  }

  const preview = document.getElementById('recategorize-preview');
  if (preview) preview.style.display = 'none';

  modal.style.display = 'flex';
  modal.offsetHeight;
  modal.classList.add('open');

  updateRecategorizePreview();
}

export function updateRecategorizePreview() {
  const catSelect = document.getElementById('recategorize-category');
  const preview = document.getElementById('recategorize-preview');
  const newPnEl = document.getElementById('recategorize-new-pn');
  if (!catSelect || !preview || !newPnEl) return;

  const newPrefix = catSelect.value;
  if (!newPrefix || !allItems.length) {
    preview.style.display = 'none';
    return;
  }

  const prefixDash = `${newPrefix}-`;
  const existingSuffixes = allItems
    .map(item => item['Part Number'] || '')
    .filter(pn => pn.startsWith(prefixDash))
    .map(pn => {
      const suffix = pn.slice(prefixDash.length);
      return /^\d+$/.test(suffix) ? parseInt(suffix, 10) : -1;
    })
    .filter(n => n >= 0);

  const nextNum = existingSuffixes.length > 0 ? Math.max(...existingSuffixes) + 1 : 0;
  const previewPn = `${newPrefix}-${String(nextNum).padStart(5, '0')}`;
  newPnEl.textContent = previewPn;
  preview.style.display = 'block';
}

export async function handleConfirmRecategorize() {
  const catSelect = document.getElementById('recategorize-category');
  const btn = document.getElementById('btn-confirm-recategorize');
  if (!catSelect || !currentItemId) return;

  const newPrefix = catSelect.value;
  if (!newPrefix) {
    showToast('Please select a new category.', 'error');
    return;
  }

  await withBusy(btn, async () => {
    try {
      showToast('Recategorizing item, please wait...');
      const result = await recategorizeItem(currentItemId, newPrefix);
      showToast(`Item recategorized as ${result['Part Number']}!`);

      const modal = document.getElementById('recategorize-modal');
      if (modal) {
        modal.classList.remove('open');
        setTimeout(() => { modal.style.display = 'none'; }, 300);
      }

      setIsFlatItemsLoaded(false);
      window.location.hash = `#/item/${result.id}`;
    } catch (err) {
      showToast(`Recategorize failed: ${err.message}`, 'error');
    }
  }, '<i class="fa-solid fa-spinner fa-spin"></i> Recategorizing...');
}
