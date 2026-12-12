import { createAssembly, deleteAssembly, fetchItem, updateAssembly } from '../api.js';
import { escapeHtml } from '../escape.js';
import { ensureAllItemsLoaded, ensureUoMsLoaded, refreshData } from './data.js';
import {
  assemblyChildList, assemblyChildSearch, assemblyChildSearchWrapper, assemblyEdgeId, assemblyInstructionsView, assemblyLength,
  assemblyLockedChild, assemblyLockedParent, assemblyMeasurementUoM, assemblyModal, assemblyModalTitle, assemblyMode,
  assemblyParentList, assemblyParentSearch, assemblyParentSearchWrapper, assemblyPcb, assemblyQuantity, assemblySelectedChildId,
  assemblySelectedParentId, btnCancelAssembly, btnCloseAssembly, btnConfirmAssembly, btnDeleteAssemblyRelation, selectedChildDesc,
  selectedChildImageBox, selectedChildPn, selectedChildRevisions, selectedChildSection, selectedParentDesc, selectedParentImageBox,
  selectedParentPn, selectedParentRevisions, selectedParentSection, setAddChildForm, setAddChildLength, setAddChildList,
  setAddChildModal, setAddChildPcb, setAddChildQuantity, setAddChildRevisionTags, setAddChildSearch, setAssemblyChildColumn,
  setAssemblyChildList, setAssemblyChildSearch, setAssemblyChildSearchWrapper, setAssemblyEdgeId, setAssemblyLength, setAssemblyLockedChild,
  setAssemblyLockedParent, setAssemblyMeasurementUoM, setAssemblyModal, setAssemblyModalTitle, setAssemblyMode, setAssemblyParentColumn,
  setAssemblyParentList, setAssemblyParentSearch, setAssemblyParentSearchWrapper, setAssemblyPcb, setAssemblyQuantity, setAssemblySelectedChildId,
  setAssemblySelectedParentId, setBtnCancelAddChild, setBtnCancelAssembly, setBtnCancelEditAssembly, setBtnCloseAddChild, setBtnCloseAssembly,
  setBtnCloseEditAssembly, setBtnConfirmAddChild, setBtnConfirmAssembly, setBtnDeleteAssembly, setBtnDeleteAssemblyRelation, setBtnSaveEditAssembly,
  setEditAssemblyItemName, setEditAssemblyLength, setEditAssemblyModal, setEditAssemblyPcb, setEditAssemblyQuantity, setSelectedChildDesc,
  setSelectedChildImageBox, setSelectedChildName, setSelectedChildPn, setSelectedChildRevisions, setSelectedChildSection, setSelectedParentDesc,
  setSelectedParentImageBox, setSelectedParentPn, setSelectedParentRevisions, setSelectedParentSection
} from './dom.js';
import { compareItemsWithDirectMatchPriority, itemMatchesQuery } from './filters.js';
import { getUomMultiplier, populateUoMDropdown, showItemPage } from './item-page.js';
import { highlightText } from './search.js';
import { allItems, currentInstructionParentId, currentItem, currentItemId, isFlatItemsLoaded, uoms } from './state.js';
import { applyRevisionTagStateColor, getLatestRevisionId, getRevisionsForPN } from './tree.js';
import { showToast } from './ui.js';
import { renderInstructionSetDetailsView } from './wi-editor.js';
// Assembly modal: link a parent and a child with a quantity, edit or delete the link.

// Unified Assembly Modal Logic
export function extractUomId(val) {
  if (!val) return null;
  if (Array.isArray(val)) {
    if (val.length === 0) return null;
    const first = val[0];
    if (typeof first === 'object' && first !== null) return first.id || null;
    return parseInt(first, 10) || null;
  }
  if (typeof val === 'object' && val !== null) {
    return val.id || null;
  }
  return parseInt(val, 10) || null;
}

export function updateMeasurementFieldVisibility() {
  if (!assemblyMeasurementUoM || !assemblyLength) return;
  const selectedUomId = assemblyMeasurementUoM.value;
  const selectedUom = (uoms || []).find(u => String(u.id) === String(selectedUomId));
  const isPiece = !selectedUom || 
    (selectedUom.Symbol && selectedUom.Symbol.toLowerCase() === 'pcs') ||
    (selectedUom.Name && selectedUom.Name.toLowerCase().includes('piece'));
  const lengthRow = assemblyLength.closest('.form-group');
  if (lengthRow) {
    lengthRow.style.display = isPiece ? 'none' : '';
  } else if (assemblyLength.parentElement && !assemblyLength.parentElement.classList.contains('modal-overlay') && !assemblyLength.parentElement.classList.contains('modal-card') && !assemblyLength.parentElement.classList.contains('modal-body')) {
    assemblyLength.parentElement.style.display = isPiece ? 'none' : '';
  } else {
    assemblyLength.style.display = isPiece ? 'none' : '';
  }
}

export function openAssemblyModal(options = {}) {
  // Re-evaluate modal and sub-element variables dynamically to support legacy fallback modes
  setAssemblyModal(document.getElementById('assembly-modal') || 
                  (options.edgeId ? document.getElementById('edit-assembly-modal') : document.getElementById('add-child-modal')));
  setBtnCloseAssembly(document.getElementById('btn-close-assembly') || 
                     (options.edgeId ? document.getElementById('btn-close-edit-assembly') : document.getElementById('btn-close-add-child')));
  setBtnCancelAssembly(document.getElementById('btn-cancel-assembly') || 
                      (options.edgeId ? document.getElementById('btn-cancel-edit-assembly') : document.getElementById('btn-cancel-add-child')));
  setBtnConfirmAssembly(document.getElementById('btn-confirm-assembly') || 
                       (options.edgeId ? document.getElementById('btn-save-edit-assembly') : document.getElementById('btn-confirm-add-child')));
  setBtnDeleteAssemblyRelation(document.getElementById('btn-delete-assembly-relation') || document.getElementById('btn-delete-assembly'));
  
  setAssemblyModalTitle(document.getElementById('assembly-modal-title'));
  setAssemblyParentColumn(document.getElementById('assembly-parent-column'));
  setAssemblyParentSearchWrapper(document.getElementById('assembly-parent-search-wrapper'));
  setAssemblyParentSearch(document.getElementById('assembly-parent-search'));
  setAssemblyParentList(document.getElementById('assembly-parent-list'));
  setSelectedParentSection(document.getElementById('selected-parent-section'));
  setSelectedParentImageBox(document.getElementById('selected-parent-image-box'));
  setSelectedParentPn(document.getElementById('selected-parent-pn'));
  setSelectedParentDesc(document.getElementById('selected-parent-desc'));
  setSelectedParentRevisions(document.getElementById('selected-parent-revisions'));

  setAssemblyChildColumn(document.getElementById('assembly-child-column'));
  setAssemblyChildSearchWrapper(document.getElementById('assembly-child-search-wrapper'));
  setAssemblyChildSearch(document.getElementById('assembly-child-search') || document.getElementById('add-child-search'));
  setAssemblyChildList(document.getElementById('assembly-child-list') || document.getElementById('add-child-list'));
  setSelectedChildSection(document.getElementById('selected-child-section') || document.getElementById('add-child-form'));
  setSelectedChildImageBox(document.getElementById('selected-child-image-box'));
  setSelectedChildPn(document.getElementById('selected-child-pn') || document.getElementById('selected-child-name'));
  setSelectedChildDesc(document.getElementById('selected-child-desc') || document.getElementById('edit-assembly-item-name'));
  setSelectedChildRevisions(document.getElementById('selected-child-revisions') || document.getElementById('add-child-revision-tags'));

  setAssemblyQuantity(document.getElementById('assembly-quantity') || 
                     (options.edgeId ? document.getElementById('edit-assembly-quantity') : document.getElementById('add-child-quantity')));
  setAssemblyLength(document.getElementById('assembly-length') || 
                   (options.edgeId ? document.getElementById('edit-assembly-length') : document.getElementById('add-child-length')));
  setAssemblyMeasurementUoM(document.getElementById('assembly-measurement-uom'));
  setAssemblyPcb(document.getElementById('assembly-pcb') || 
                (options.edgeId ? document.getElementById('edit-assembly-pcb') : document.getElementById('add-child-pcb')));

  if (assemblyMeasurementUoM) {
    populateUoMDropdown(assemblyMeasurementUoM);
    // Remove old listener to avoid duplicates
    assemblyMeasurementUoM.removeEventListener('change', updateMeasurementFieldVisibility);
    assemblyMeasurementUoM.addEventListener('change', updateMeasurementFieldVisibility);
  }
  ensureUoMsLoaded().then(() => {
    if (assemblyMeasurementUoM) {
      const cur = assemblyMeasurementUoM.value;
      populateUoMDropdown(assemblyMeasurementUoM);
      if (cur) assemblyMeasurementUoM.value = cur;
      updateMeasurementFieldVisibility();
    }
  });

  // Legacy variables for test compatibility
  setAddChildModal(assemblyModal);
  setBtnCloseAddChild(btnCloseAssembly);
  setAddChildSearch(assemblyChildSearch);
  setAddChildList(assemblyChildList);
  setAddChildForm(selectedChildSection);
  setSelectedChildName(selectedChildPn);
  setAddChildRevisionTags(selectedChildRevisions);
  setAddChildQuantity(assemblyQuantity);
  setAddChildLength(assemblyLength);
  setAddChildPcb(assemblyPcb);
  setBtnCancelAddChild(btnCancelAssembly);
  setBtnConfirmAddChild(btnConfirmAssembly);

  setEditAssemblyModal(assemblyModal);
  setBtnCloseEditAssembly(btnCloseAssembly);
  setEditAssemblyItemName(selectedChildDesc);
  setEditAssemblyQuantity(assemblyQuantity);
  setEditAssemblyLength(assemblyLength);
  setEditAssemblyPcb(assemblyPcb);
  setBtnDeleteAssembly(btnDeleteAssemblyRelation);
  setBtnCancelEditAssembly(btnCancelAssembly);
  setBtnSaveEditAssembly(btnConfirmAssembly);

  if (!assemblyModal) return;

  setAssemblySelectedParentId(options.parentId || null);
  setAssemblySelectedChildId(options.childId || null);
  setAssemblyLockedParent(!!options.parentId);
  setAssemblyLockedChild(!!options.childId);
  
  if (options.edgeId) {
    setAssemblyMode('edit');
    setAssemblyEdgeId(options.edgeId);
    setAssemblyLockedParent(true);
    setAssemblyLockedChild(true);
    
    if (assemblyModalTitle) assemblyModalTitle.textContent = "Edit Assembly Properties";
    if (btnDeleteAssemblyRelation) btnDeleteAssemblyRelation.style.display = 'block';
    
    if (assemblyQuantity) assemblyQuantity.value = options.quantity !== null && options.quantity !== undefined ? options.quantity : 1;
    
    let selectedUom = options.uom_id || options.uom;
    if (!selectedUom && assemblySelectedChildId) {
      const childItem = allItems.find(item => item.id === assemblySelectedChildId) ||
                        (currentItem && currentItem.id === assemblySelectedChildId ? currentItem : null);
      if (childItem) {
        selectedUom = extractUomId(childItem["Consumption UoM"]) ||
                      extractUomId(childItem["Purchase UoM"]) || '';
      }
    }
    
    if (assemblyLength) {
      const mult = getUomMultiplier(selectedUom);
      const rawLen = options.length !== null && options.length !== undefined ? parseFloat(options.length) : 0;
      assemblyLength.value = mult !== 0 ? rawLen / mult : rawLen;
    }

    if (assemblyMeasurementUoM && selectedUom) {
      assemblyMeasurementUoM.value = selectedUom;
    }
    if (assemblyPcb) assemblyPcb.value = options.pcb_symbol || '';
    
    if (options.node) {
      if (!assemblySelectedParentId) setAssemblySelectedParentId(options.node.parent_id);
      if (!assemblySelectedChildId) setAssemblySelectedChildId(options.node.id);
    }
  } else {
    setAssemblyMode('create');
    setAssemblyEdgeId(null);
    
    if (assemblyModalTitle) assemblyModalTitle.textContent = "Add Assembly Relation";
    if (btnDeleteAssemblyRelation) btnDeleteAssemblyRelation.style.display = 'none';
    
    if (assemblyQuantity) assemblyQuantity.value = 1;
    if (assemblyLength) assemblyLength.value = 0;
    
    let defaultChildUom = '';
    if (assemblySelectedChildId) {
      const childItem = allItems.find(item => item.id === assemblySelectedChildId) ||
                        (currentItem && currentItem.id === assemblySelectedChildId ? currentItem : null);
      if (childItem) {
        defaultChildUom = extractUomId(childItem["Consumption UoM"]) ||
                          extractUomId(childItem["Purchase UoM"]) || '';
      }
    }
    if (assemblyMeasurementUoM) {
      if (defaultChildUom) {
        assemblyMeasurementUoM.value = defaultChildUom;
      } else {
        const pieceUom = (uoms || []).find(u => u && u.Name && (u.Name.toLowerCase() === 'piece' || (u.Symbol && u.Symbol.toLowerCase() === 'pcs')));
        if (pieceUom) assemblyMeasurementUoM.value = pieceUom.id;
      }
    }
    if (assemblyPcb) assemblyPcb.value = '';
  }

  if (assemblyParentSearch) {
    assemblyParentSearch.value = '';
    if (assemblyParentList) {
      assemblyParentList.innerHTML = '<div class="tab-description" style="margin: 0; font-style: italic; text-align: center;">Type to search for a parent item...</div>';
    }
  }

  if (assemblyChildSearch) {
    assemblyChildSearch.value = '';
    if (assemblyChildList) {
      assemblyChildList.innerHTML = '<div class="tab-description" style="margin: 0; font-style: italic; text-align: center;">Type to search for a child item...</div>';
    }
  }

  // Open modal synchronously
  assemblyModal.style.display = 'flex';
  assemblyModal.offsetHeight;
  assemblyModal.classList.add('open');

  updateSelectedParentDisplay();
  updateSelectedChildDisplay();
  checkAssemblyConfirmState();
  updateMeasurementFieldVisibility();

  // Load items and UoMs data asynchronously in the background
  Promise.all([ensureUoMsLoaded(), ensureAllItemsLoaded()]).then(async () => {
    if (assemblyMeasurementUoM) {
      const cur = assemblyMeasurementUoM.value;
      populateUoMDropdown(assemblyMeasurementUoM);
      if (cur) assemblyMeasurementUoM.value = cur;
    }
    if (assemblySelectedParentId && !allItems.find(item => item.id === assemblySelectedParentId)) {
      try {
        const pItem = (currentItem && currentItem.id === assemblySelectedParentId) ? currentItem : await fetchItem(assemblySelectedParentId);
        if (pItem && pItem.id) {
          const idx = allItems.findIndex(i => i.id === pItem.id);
          if (idx >= 0) allItems[idx] = pItem;
          else allItems.push(pItem);
        }
      } catch (e) {
        console.error("Failed to fetch parent item:", e);
      }
    }
    if (assemblySelectedChildId && !allItems.find(item => item.id === assemblySelectedChildId)) {
      try {
        const cItem = (currentItem && currentItem.id === assemblySelectedChildId) ? currentItem : await fetchItem(assemblySelectedChildId);
        if (cItem && cItem.id) {
          const idx = allItems.findIndex(i => i.id === cItem.id);
          if (idx >= 0) allItems[idx] = cItem;
          else allItems.push(cItem);
        }
      } catch (e) {
        console.error("Failed to fetch child item:", e);
      }
    }
    updateSelectedParentDisplay();
    updateSelectedChildDisplay();
    checkAssemblyConfirmState();
    updateMeasurementFieldVisibility();
    if (assemblyParentSearch && assemblyParentSearch.value.trim()) {
      renderAssemblyParentList();
    }
    if (assemblyChildSearch && assemblyChildSearch.value.trim()) {
      renderAssemblyChildList();
    }
    if (!assemblyLockedParent && assemblyParentSearch) {
      assemblyParentSearch.focus();
    } else if (!assemblyLockedChild && assemblyChildSearch) {
      assemblyChildSearch.focus();
    }
  });
}

export function closeAssemblyModal() {
  if (!assemblyModal) return;
  assemblyModal.classList.remove('open');
  setTimeout(() => { assemblyModal.style.display = 'none'; }, 300);
}

export function updateSelectedParentDisplay() {
  if (!selectedParentSection) return;
  if (!assemblySelectedParentId) {
    selectedParentSection.style.display = 'none';
    if (assemblyParentSearchWrapper) assemblyParentSearchWrapper.style.display = 'flex';
    return;
  }

  let parentItem = allItems.find(item => item.id === assemblySelectedParentId);
  if (!parentItem && currentItem && currentItem.id === assemblySelectedParentId) {
    parentItem = currentItem;
  }
  if (!parentItem) {
    selectedParentSection.style.display = 'none';
    if (assemblyParentSearchWrapper) assemblyParentSearchWrapper.style.display = 'flex';
    return;
  }

  selectedParentSection.style.display = 'flex';
  if (assemblyParentSearchWrapper) assemblyParentSearchWrapper.style.display = 'none';
  
  const btnChange = document.getElementById('btn-change-parent');
  if (btnChange) {
    btnChange.style.display = assemblyLockedParent ? 'none' : 'flex';
  }
  
  const parentTitleEl = document.getElementById('selected-parent-title');
  if (parentTitleEl) {
    parentTitleEl.innerHTML = 'Selected Parent' + (assemblyLockedParent ? ' <i class="fa-solid fa-lock" style="margin-left: 0.35rem; color: var(--color-gold-bright); font-size: 0.8rem;" title="Locked"></i>' : '');
  }
  
  const legacyParentNameEl = document.getElementById('selected-parent-name');
  if (legacyParentNameEl) {
    legacyParentNameEl.textContent = `${parentItem["Part Number"]} - ${parentItem["Item description"] || 'No description'}`;
  }
  
  if (selectedParentPn && selectedParentPn !== legacyParentNameEl) selectedParentPn.textContent = parentItem["Part Number"] || 'N/A';
  if (selectedParentDesc) {
    selectedParentDesc.textContent = parentItem["Item description"] || 'No description';
    selectedParentDesc.title = parentItem["Item description"] || 'No description';
  }

  if (selectedParentImageBox) {
    selectedParentImageBox.innerHTML = '';
    const images = parentItem["Image"] || [];
    if (images.length > 0) {
      const img = document.createElement('img');
      img.src = images[0].url;
      img.style.width = '100%';
      img.style.height = '100%';
      img.style.objectFit = 'cover';
      selectedParentImageBox.appendChild(img);
    } else {
      selectedParentImageBox.innerHTML = '<span style="font-size: 1.25rem;">📦</span>';
    }
  }

  if (selectedParentRevisions) {
    selectedParentRevisions.innerHTML = '';
    const revs = getRevisionsForPN(parentItem["Part Number"]);
    if (revs.length > 0) {
      revs.forEach(revItem => {
        const tag = document.createElement('span');
        tag.className = 'revision-tag';
        tag.textContent = revItem.revision || 'N/A';
        const isActive = revItem.id === assemblySelectedParentId;
        if (isActive) {
          tag.classList.add('active');
        }
        applyRevisionTagStateColor(tag, revItem.state, isActive);
        if (revItem.state) {
          tag.title = `State: ${revItem.state}`;
        }
        tag.style.cursor = 'pointer';
        tag.addEventListener('click', (e) => {
          e.stopPropagation();
          setAssemblySelectedParentId(revItem.id);
          updateSelectedParentDisplay();
          checkAssemblyConfirmState();
        });
        selectedParentRevisions.appendChild(tag);
      });
      const wrapper = document.getElementById('selected-parent-revisions-wrapper');
      if (wrapper) wrapper.style.display = 'flex';
    } else {
      const wrapper = document.getElementById('selected-parent-revisions-wrapper');
      if (wrapper) wrapper.style.display = 'none';
    }
  }
}

export function updateSelectedChildDisplay() {
  if (!selectedChildSection) return;
  if (!assemblySelectedChildId) {
    selectedChildSection.style.display = 'none';
    if (assemblyChildSearchWrapper) assemblyChildSearchWrapper.style.display = 'flex';
    return;
  }

  let childItem = allItems.find(item => item.id === assemblySelectedChildId);
  if (!childItem && currentItem && currentItem.id === assemblySelectedChildId) {
    childItem = currentItem;
  }
  if (!childItem) {
    selectedChildSection.style.display = 'none';
    if (assemblyChildSearchWrapper) assemblyChildSearchWrapper.style.display = 'flex';
    return;
  }

  selectedChildSection.style.display = 'flex';
  if (assemblyChildSearchWrapper) assemblyChildSearchWrapper.style.display = 'none';
  
  const btnChange = document.getElementById('btn-change-child');
  if (btnChange) {
    btnChange.style.display = assemblyLockedChild ? 'none' : 'flex';
  }

  if (assemblyMeasurementUoM) {
    if (assemblyMode !== 'edit') {
      const childUom = extractUomId(childItem["Consumption UoM"]) ||
                       extractUomId(childItem["Purchase UoM"]) || '';
      if (childUom) {
        assemblyMeasurementUoM.value = childUom;
      } else {
        const pieceUom = (uoms || []).find(u => u && u.Name && (u.Name.toLowerCase() === 'piece' || (u.Symbol && u.Symbol.toLowerCase() === 'pcs')));
        if (pieceUom) assemblyMeasurementUoM.value = pieceUom.id;
      }
    }
    updateMeasurementFieldVisibility();
  }
  
  const childTitleEl = document.getElementById('selected-child-title');
  if (childTitleEl) {
    childTitleEl.innerHTML = 'Selected Child' + (assemblyLockedChild ? ' <i class="fa-solid fa-lock" style="margin-left: 0.35rem; color: var(--color-gold-bright); font-size: 0.8rem;" title="Locked"></i>' : '');
  }
  
  const legacyChildNameEl = document.getElementById('selected-child-name');
  if (legacyChildNameEl) {
    legacyChildNameEl.textContent = `${childItem["Part Number"]} - ${childItem["Item description"] || 'No description'}`;
  }
  
  if (selectedChildPn && selectedChildPn !== legacyChildNameEl) selectedChildPn.textContent = childItem["Part Number"] || 'N/A';
  if (selectedChildDesc) {
    selectedChildDesc.textContent = childItem["Item description"] || 'No description';
    selectedChildDesc.title = childItem["Item description"] || 'No description';
  }

  if (selectedChildImageBox) {
    selectedChildImageBox.innerHTML = '';
    const images = childItem["Image"] || [];
    if (images.length > 0) {
      const img = document.createElement('img');
      img.src = images[0].url;
      img.style.width = '100%';
      img.style.height = '100%';
      img.style.objectFit = 'cover';
      selectedChildImageBox.appendChild(img);
    } else {
      selectedChildImageBox.innerHTML = '<span style="font-size: 1.25rem;">📦</span>';
    }
  }

  if (selectedChildRevisions) {
    selectedChildRevisions.innerHTML = '';
    const revs = getRevisionsForPN(childItem["Part Number"]);
    if (revs.length > 0) {
      revs.forEach(revItem => {
        const tag = document.createElement('span');
        tag.className = 'revision-tag';
        tag.textContent = revItem.revision || 'N/A';
        const isActive = revItem.id === assemblySelectedChildId;
        if (isActive) {
          tag.classList.add('active');
        }
        applyRevisionTagStateColor(tag, revItem.state, isActive);
        if (revItem.state) {
          tag.title = `State: ${revItem.state}`;
        }
        tag.style.cursor = 'pointer';
        tag.addEventListener('click', (e) => {
          e.stopPropagation();
          setAssemblySelectedChildId(revItem.id);
          updateSelectedChildDisplay();
          checkAssemblyConfirmState();
        });
        selectedChildRevisions.appendChild(tag);
      });
      const wrapper = document.getElementById('selected-child-revisions-wrapper');
      if (wrapper) wrapper.style.display = 'flex';
    } else {
      const wrapper = document.getElementById('selected-child-revisions-wrapper');
      if (wrapper) wrapper.style.display = 'none';
    }
  }
}

export function checkAssemblyConfirmState() {
  if (!btnConfirmAssembly) return;
  const isValid = assemblySelectedParentId && 
                  assemblySelectedChildId && 
                  (assemblySelectedParentId !== assemblySelectedChildId);
  btnConfirmAssembly.disabled = !isValid;
}

export function isItemEolOrDeprecated(item) {
  if (!item) return false;
  const stateObj = item["State"] !== undefined ? item["State"] : item.state;
  let stateStr = '';
  if (stateObj) {
    if (Array.isArray(stateObj)) {
      stateStr = (stateObj[0] && stateObj[0].value) ? stateObj[0].value : (typeof stateObj[0] === 'string' ? stateObj[0] : '');
    } else if (typeof stateObj === 'object') {
      stateStr = stateObj.value || '';
    } else {
      stateStr = String(stateObj);
    }
  }
  const s = stateStr.trim().toLowerCase();
  if (!s) return false;
  return (
    s.includes('eol') ||
    s.includes('obsolete') ||
    s.includes('superseded') ||
    s.includes('discard') ||
    s.includes('do not use') ||
    s.includes('use up') ||
    s.includes('finish stock')
  );
}

export function renderAssemblyParentList() {
  if (!assemblyParentList) return;
  assemblyParentList.innerHTML = '';
  const query = assemblyParentSearch ? assemblyParentSearch.value.toLowerCase().trim() : '';
  if (!query) {
    assemblyParentList.innerHTML = '<div class="tab-description" style="margin: 0; font-style: italic; text-align: center;">Type to search for a parent item...</div>';
    return;
  }

  if (!isFlatItemsLoaded || allItems.length <= 1) {
    assemblyParentList.innerHTML = '<div class="tab-description" style="margin: 0; font-style: italic; text-align: center;"><i class="fa-solid fa-spinner fa-spin"></i> Loading item directory...</div>';
    ensureAllItemsLoaded().then(() => {
      if (assemblyParentSearch && assemblyParentSearch.value.toLowerCase().trim() === query) {
        renderAssemblyParentList();
      }
    });
    return;
  }

  const matches = allItems.filter(item => {
    if (item.id === assemblySelectedChildId) return false;
    return itemMatchesQuery(item, query, 'all');
  });

  if (matches.length === 0) {
    assemblyParentList.innerHTML = '<div class="tab-description" style="margin: 0; font-style: italic; text-align: center;">No matching items found.</div>';
    return;
  }

  const uniqueItems = [];
  const pnsSeen = new Set();
  matches.forEach(item => {
    if (item["Part Number"] && !pnsSeen.has(item["Part Number"])) {
      pnsSeen.add(item["Part Number"]);
      const latest = getLatestRevisionId(item["Part Number"], item.id);
      const latestItem = allItems.find(i => i.id === latest) || item;
      uniqueItems.push(latestItem);
    }
  });

  uniqueItems.sort((a, b) => compareItemsWithDirectMatchPriority(a, b, query));

  uniqueItems.forEach(item => {
    const isEol = isItemEolOrDeprecated(item);
    const row = document.createElement('div');
    row.className = `add-related-item-row${isEol ? ' is-eol' : ''}`;
    row.style.cursor = 'pointer';
    
    let pnStyle = 'font-weight: 500; font-family: monospace;';
    let descStyle = 'font-size: 0.8rem; color: var(--text-secondary); text-overflow: ellipsis; overflow: hidden; white-space: nowrap;';
    if (isEol) {
      pnStyle += ' color: #ef4444;';
      descStyle = 'font-size: 0.8rem; color: rgba(239, 68, 68, 0.85); text-overflow: ellipsis; overflow: hidden; white-space: nowrap;';
    }

    const stateObj = item["State"] !== undefined ? item["State"] : item.state;
    let displayState = '';
    if (stateObj) {
      if (Array.isArray(stateObj)) displayState = (stateObj[0] && stateObj[0].value) ? stateObj[0].value : (typeof stateObj[0] === 'string' ? stateObj[0] : '');
      else if (typeof stateObj === 'object') displayState = stateObj.value || '';
      else displayState = String(stateObj);
    }
    const eolTag = isEol && displayState ? `<span class="badge badge-eol-warning">${escapeHtml(displayState)}</span>` : '';

    row.innerHTML = `
      <div class="row-pn" style="${pnStyle}">${highlightText(item["Part Number"] || '', query)}${eolTag}</div>
      <div class="row-desc" style="${descStyle}">${item["Item description"] ? highlightText(item["Item description"], query) : 'No description'}</div>
    `;
    row.addEventListener('click', () => {
      setAssemblySelectedParentId(item.id);
      updateSelectedParentDisplay();
      checkAssemblyConfirmState();
    });
    assemblyParentList.appendChild(row);
  });
}

export function renderAssemblyChildList() {
  if (!assemblyChildList) return;
  assemblyChildList.innerHTML = '';
  const query = assemblyChildSearch ? assemblyChildSearch.value.toLowerCase().trim() : '';
  if (!query) {
    assemblyChildList.innerHTML = '<div class="tab-description" style="margin: 0; font-style: italic; text-align: center;">Type to search for a child item...</div>';
    return;
  }

  if (!isFlatItemsLoaded || allItems.length <= 1) {
    assemblyChildList.innerHTML = '<div class="tab-description" style="margin: 0; font-style: italic; text-align: center;"><i class="fa-solid fa-spinner fa-spin"></i> Loading item directory...</div>';
    ensureAllItemsLoaded().then(() => {
      if (assemblyChildSearch && assemblyChildSearch.value.toLowerCase().trim() === query) {
        renderAssemblyChildList();
      }
    });
    return;
  }

  const matches = allItems.filter(item => {
    if (item.id === assemblySelectedParentId) return false;
    return itemMatchesQuery(item, query, 'all');
  });

  if (matches.length === 0) {
    assemblyChildList.innerHTML = '<div class="tab-description" style="margin: 0; font-style: italic; text-align: center;">No matching items found.</div>';
    return;
  }

  const uniqueItems = [];
  const pnsSeen = new Set();
  matches.forEach(item => {
    if (item["Part Number"] && !pnsSeen.has(item["Part Number"])) {
      pnsSeen.add(item["Part Number"]);
      const latest = getLatestRevisionId(item["Part Number"], item.id);
      const latestItem = allItems.find(i => i.id === latest) || item;
      uniqueItems.push(latestItem);
    }
  });

  uniqueItems.sort((a, b) => compareItemsWithDirectMatchPriority(a, b, query));

  uniqueItems.forEach(item => {
    const isEol = isItemEolOrDeprecated(item);
    const row = document.createElement('div');
    row.className = `add-related-item-row${isEol ? ' is-eol' : ''}`;
    row.style.cursor = 'pointer';
    
    let pnStyle = 'font-weight: 500; font-family: monospace;';
    let descStyle = 'font-size: 0.8rem; color: var(--text-secondary); text-overflow: ellipsis; overflow: hidden; white-space: nowrap;';
    if (isEol) {
      pnStyle += ' color: #ef4444;';
      descStyle = 'font-size: 0.8rem; color: rgba(239, 68, 68, 0.85); text-overflow: ellipsis; overflow: hidden; white-space: nowrap;';
    }

    const stateObj = item["State"] !== undefined ? item["State"] : item.state;
    let displayState = '';
    if (stateObj) {
      if (Array.isArray(stateObj)) displayState = (stateObj[0] && stateObj[0].value) ? stateObj[0].value : (typeof stateObj[0] === 'string' ? stateObj[0] : '');
      else if (typeof stateObj === 'object') displayState = stateObj.value || '';
      else displayState = String(stateObj);
    }
    const eolTag = isEol && displayState ? `<span class="badge badge-eol-warning">${escapeHtml(displayState)}</span>` : '';

    row.innerHTML = `
      <div class="row-pn" style="${pnStyle}">${highlightText(item["Part Number"] || '', query)}${eolTag}</div>
      <div class="row-desc" style="${descStyle}">${item["Item description"] ? highlightText(item["Item description"], query) : 'No description'}</div>
    `;
    row.addEventListener('click', () => {
      setAssemblySelectedChildId(item.id);
      updateSelectedChildDisplay();
      checkAssemblyConfirmState();
    });
    assemblyChildList.appendChild(row);
  });
}

export async function handleConfirmAssembly() {
  if (assemblyMode !== 'edit') {
    if (!assemblySelectedParentId || !assemblySelectedChildId) return;
  }

  const qty = parseInt(assemblyQuantity ? assemblyQuantity.value : 1) || 1;
  const rawLen = parseFloat(assemblyLength ? assemblyLength.value : 0) || 0;
  const uomId = assemblyMeasurementUoM && assemblyMeasurementUoM.value ? parseInt(assemblyMeasurementUoM.value, 10) : null;
  const mult = getUomMultiplier(uomId);
  const len = rawLen * mult;
  const pcb = assemblyPcb ? assemblyPcb.value.trim() : '';

  try {
    if (btnConfirmAssembly) {
      btnConfirmAssembly.disabled = true;
      btnConfirmAssembly.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Saving...';
    }

    if (assemblyMode === 'edit') {
      if (uomId !== null && uomId !== undefined) {
        await updateAssembly(assemblyEdgeId, qty, len, pcb, assemblySelectedParentId, assemblySelectedChildId, uomId);
      } else {
        await updateAssembly(assemblyEdgeId, qty, len, pcb, assemblySelectedParentId, assemblySelectedChildId);
      }
      showToast('Assembly properties saved.');
    } else {
      if (uomId !== null && uomId !== undefined) {
        await createAssembly(assemblySelectedParentId, assemblySelectedChildId, qty, len, pcb, uomId);
      } else {
        await createAssembly(assemblySelectedParentId, assemblySelectedChildId, qty, len, pcb);
      }
      showToast('Assembly updated successfully.');
    }

    closeAssemblyModal();
    await refreshData();
    if (assemblyInstructionsView && assemblyInstructionsView.style.display !== 'none' && currentInstructionParentId) {
      await renderInstructionSetDetailsView();
    } else if (currentItemId) {
      await showItemPage(currentItemId);
    }
  } catch (err) {
    showToast(`Failed to save: ${err.message}`, 'error');
  } finally {
    if (btnConfirmAssembly) {
      btnConfirmAssembly.disabled = false;
      btnConfirmAssembly.innerHTML = 'Save';
    }
  }
}

export async function handleDeleteAssemblyRelation() {
  if (!assemblyEdgeId) return;
  
  if (!confirm("Are you sure you want to remove this item from the assembly relation?")) {
    return;
  }
  
  try {
    showToast('Removing from assembly...');
    if (btnDeleteAssemblyRelation) btnDeleteAssemblyRelation.disabled = true;
    
    await deleteAssembly(assemblyEdgeId);
    
    showToast('Item removed from assembly.');
    closeAssemblyModal();
    await refreshData();
    if (currentItemId) {
      await showItemPage(currentItemId);
    }
  } catch (err) {
    showToast(`Failed to remove: ${err.message}`, 'error');
  } finally {
    if (btnDeleteAssemblyRelation) {
      btnDeleteAssemblyRelation.disabled = false;
    }
  }
}

// Legacy wrappers for test and backward compatibility
export function openAddChildModal(parentId) {
  openAssemblyModal({ parentId });
}

export function renderAddChildList() {
  renderAssemblyChildList();
}

export function selectChildItem(item) {
  setAssemblySelectedChildId(item.id);
  updateSelectedChildDisplay();
  checkAssemblyConfirmState();
}

export function handleConfirmAddChild() {
  handleConfirmAssembly();
}

export function openEditAssemblyModal(node) {
  openAssemblyModal({
    edgeId: node.edge_id,
    parentId: node.parent_id,
    childId: node.id,
    quantity: node.quantity,
    length: node.length,
    pcb_symbol: node.pcb_symbol,
    node: node
  });
}

export function handleSaveEditAssembly() {
  handleConfirmAssembly();
}

export function handleDeleteAssembly() {
  handleDeleteAssemblyRelation();
}

export function getFullPn(item) {
  if (!item) return '';
  if (item["Full PN"]) return item["Full PN"];
  const pn = item["Part Number"] || item["part_number"] || item["pn_number"] || '';
  const rev = item["Revision"] || item["revision"] || '';
  if (rev) {
    if (pn.includes('Rev.')) return pn;
    return `${pn} Rev.${rev}`;
  }
  return pn;
}
