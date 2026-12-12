import { addItemRevision, uploadDatasheet } from './api.js';
import {
  checkAssemblyConfirmState, closeAssemblyModal, handleConfirmAddChild, handleConfirmAssembly, handleDeleteAssembly, handleDeleteAssemblyRelation,
  handleSaveEditAssembly, isItemEolOrDeprecated, openAddChildModal, openAssemblyModal, openEditAssemblyModal, renderAddChildList,
  renderAssemblyChildList, renderAssemblyParentList, selectChildItem, updateSelectedChildDisplay, updateSelectedParentDisplay
} from './explorer/assembly-modal.js';
import {
  checkBackendHealth, ensureAllItemsLoaded, ensureManufacturersLoaded, loadDefaultView, refreshData
} from './explorer/data.js';
import {
  assemblyChildSearch, assemblyMeasurementUoM, assemblyParentSearch, bomExplorerView, btnAddItemTrigger, btnBack,
  btnCancelCreateItem, btnCancelDuplicateItem, btnCancelInventoryReport, btnCloseCreateItem, btnCloseDrawer, btnCloseDuplicateItem,
  btnCloseInventoryReport, btnConfirmCreateItem, btnConfirmDuplicateItem, btnConfirmInventoryReport, btnDuplicate, btnExportExcel,
  btnExportMenu, btnFilter, btnRefresh, btnRevert, btnSave, createItemModal,
  dragDropOverlay, drawerOverlay, duplicateItemCategory, duplicateItemDescription, duplicateItemModal, duplicateOptChildren,
  duplicateOptInstructions, duplicateOptParents, duplicateOptPhotos, effectiveUnitPriceDisplay, exportMenuDropdown, filterDrawer,
  headerDefaultBrand, headerItemActions, headerItemDesc, headerItemPn, headerItemReminder, inputBlackbox,
  inputConsumptionUoM, inputDescription, inputExternalPn, inputLotSize, inputManufacturer, inputNotes,
  inputPhotoFile, inputPrice, inputPurchaseKit, inputPurchaseUoM, inputSource, inputSourcedBy,
  inputState, inputTargetBuildQty, inputUnitPrice, inventoryReportModal, itemDetailsView, lotSizeError,
  menuExportDirect, menuExportInventory, priceUomLabel, searchInput, setAssemblyMeasurementUoM, setAssemblySelectedChildId,
  setAssemblySelectedParentId, setBomExplorerView, setBtnCancelDuplicateItem, setBtnCancelInventoryReport, setBtnCloseDrawer, setBtnCloseDuplicateItem,
  setBtnCloseInventoryReport, setBtnConfirmDuplicateItem, setBtnConfirmInventoryReport, setBtnDuplicate, setBtnExportExcel, setBtnExportMenu,
  setBtnFilter, setBtnRefresh, setDrawerOverlay, setDuplicateItemCategory, setDuplicateItemDescription, setDuplicateItemModal,
  setDuplicateOptChildren, setDuplicateOptInstructions, setDuplicateOptParents, setDuplicateOptPhotos, setEffectiveUnitPriceDisplay, setExportMenuDropdown,
  setFilterDrawer, setHeaderDefaultBrand, setHeaderItemActions, setHeaderItemDesc, setHeaderItemPn, setHeaderItemReminder,
  setInputConsumptionUoM, setInputLotSize, setInputPrice, setInputPurchaseKit, setInputPurchaseUoM, setInputTargetBuildQty,
  setInputUnitPrice, setInventoryReportModal, setItemDetailsView, setLotSizeError, setMenuExportDirect, setMenuExportInventory,
  setPriceUomLabel, setSearchInput, setStatusIndicator, setStatusText, setTreeContainer, statusIndicator,
  statusText, titleDesc, titlePn, treeContainer
} from './explorer/dom.js';
import {
  applyFilterAndRender, applyStructuralFilter, compareItemsWithDirectMatchPriority, filterNode, getFilterHasChildren, getFilterHasParents,
  getSearchMode, itemMatchesQuery, nodeMatchesQuery, renderBatchButton, renderDrawerCategories, renderDrawerStates,
  renderDrawerStructural, resetSearchState
} from './explorer/filters.js';
import {
  closeCreateItemModal, closeDuplicateItemModal, closeInventoryReportModal, handleConfirmCreateItem, handleConfirmDuplicateItem, handleConfirmRecategorize,
  openCreateItemModal, openDuplicateItemModal, openInventoryReportModal, openRecategorizeModal, updateRecategorizePreview
} from './explorer/item-dialogs.js';
import {
  checkChanges, closeGalleryOverlay, createRelationRowElement, formatPriceNumber, handleDroppedFiles, handleLotSizeInput,
  handleSeverRelation, handleTotalPriceInput, handleUnitPriceInput, hasUnsavedChanges, navigateGallery, openGalleryOverlay,
  populateManufacturersDropdown, renderDatasheetsList, renderGallery, renderItemRelations, renderRevisionTags, revertChanges,
  saveChanges, showItemPage, updateHeaderItemReminder, updateHeaderScrollState, updatePriceDisplay
} from './explorer/item-page.js';
import { closeItemPicker, initItemPicker, openItemPicker, selectItemInPicker } from './explorer/item-picker.js';
import { handleBackNavigation, handleRouting } from './explorer/router.js';
import {
  hasNumericChar, isDirectPnOrSearchHelperMatch, itemMatchesQuery as matchItemQuery
} from './explorer/search.js';
import {
  allItems, categoryRules, currentActionItems, currentDatasheets, currentImages, currentInstructionSteps,
  currentItemId, currentViewMode, disabledCategories, disabledStates, filteredTree, isFlatItemsLoaded,
  manufacturers, originalData, rawTree, searchMode, searchQuery, setCurrentItemId,
  setFilterHasChildren, setFilterHasParents, setIsExplicitSearch, setIsFlatItemsLoaded, setSearchMode, setSearchQuery,
  STATE_COLORS
} from './explorer/state.js';
import {
  applyRevisionTagStateColor, getItemState, getParentAssemblyCount, getRevisionsForPN, getStateColor, getViewMode,
  renderFlatBomRow, renderFlatBomTable, renderTreeTable, setViewMode, sortTreeNodesRecursively, updateParentCounts
} from './explorer/tree.js';
import { initProductionRequirements } from './explorer/production-requirements.js';
import { initTbdButton } from './explorer/tbd.js';
import { initPhone, onPhoneModeChange, showPhoneExplorer } from './phone/phone.js';
import { setButtonLoading, showConfirmModal, showLoadingToast, showToast, withBusy } from './explorer/ui.js';
import {
  evaluateInstructionText, initInstructionEventListeners, loadInstructionSetsForItem, openAssemblyInstructionsView, openInstructionStepModal, renderInstructionSetDetailsView,
  updateStepTextPreview
} from './explorer/wi-editor.js';


/**
 * Show a spinner on a button while an async operation runs.
 * Returns a cleanup function that restores the original content.
 */

/**
 * Runs fn() with isBusy guard, spinner on btn, and optional global lockClass on body.
 * Returns the fn() result or undefined if already busy.
 */


// Default view state — paginated top-level production items


function showPhoneExplorerIfVisible() {
  if (bomExplorerView && bomExplorerView.style.display !== 'none') showPhoneExplorer();
}

async function init() {
  setBomExplorerView(document.getElementById('bom-explorer-view') || bomExplorerView);
  setItemDetailsView(document.getElementById('item-details-view') || itemDetailsView);
  setTreeContainer(document.getElementById('tree-container') || treeContainer);
  setSearchInput(document.getElementById('search-input') || searchInput);
  setBtnRefresh(document.getElementById('btn-refresh') || btnRefresh);
  setStatusIndicator(document.getElementById('status-indicator') || statusIndicator);
  setStatusText(document.getElementById('status-text') || statusText);
  setBtnFilter(document.getElementById('btn-filter') || btnFilter);
  setFilterDrawer(document.getElementById('filter-drawer') || filterDrawer);
  setBtnCloseDrawer(document.getElementById('btn-close-drawer') || btnCloseDrawer);
  setDrawerOverlay(document.getElementById('drawer-overlay') || drawerOverlay);
  setInputPrice(document.getElementById('input-price') || inputPrice);
  setInputLotSize(document.getElementById('input-lot-size') || inputLotSize);
  setInputUnitPrice(document.getElementById('input-unit-price') || inputUnitPrice);
  setLotSizeError(document.getElementById('lot-size-error') || lotSizeError);
  setPriceUomLabel(document.getElementById('price-uom-label') || priceUomLabel);
  setEffectiveUnitPriceDisplay(document.getElementById('effective-unit-price-display') || effectiveUnitPriceDisplay);
  setInputPurchaseUoM(document.getElementById('input-purchase-uom') || inputPurchaseUoM);
  setInputConsumptionUoM(document.getElementById('input-consumption-uom') || inputConsumptionUoM);
  setAssemblyMeasurementUoM(document.getElementById('assembly-measurement-uom') || assemblyMeasurementUoM);
  setInputPurchaseKit(document.getElementById('input-purchase-kit') || inputPurchaseKit);
  setBtnExportExcel(document.getElementById('btn-export-excel') || btnExportExcel);
  setBtnExportMenu(document.getElementById('btn-export-menu') || btnExportMenu);
  setExportMenuDropdown(document.getElementById('export-menu-dropdown') || exportMenuDropdown);
  setMenuExportDirect(document.getElementById('menu-export-direct') || menuExportDirect);
  setMenuExportInventory(document.getElementById('menu-export-inventory') || menuExportInventory);
  setInventoryReportModal(document.getElementById('inventory-report-modal') || inventoryReportModal);
  setBtnCloseInventoryReport(document.getElementById('btn-close-inventory-report') || btnCloseInventoryReport);
  setBtnCancelInventoryReport(document.getElementById('btn-cancel-inventory-report') || btnCancelInventoryReport);
  setBtnConfirmInventoryReport(document.getElementById('btn-confirm-inventory-report') || btnConfirmInventoryReport);
  setInputTargetBuildQty(document.getElementById('input-target-build-qty') || inputTargetBuildQty);

  setBtnDuplicate(document.getElementById('btn-duplicate') || btnDuplicate);
  setDuplicateItemModal(document.getElementById('duplicate-item-modal') || duplicateItemModal);
  setDuplicateItemCategory(document.getElementById('duplicate-item-category') || duplicateItemCategory);
  setDuplicateItemDescription(document.getElementById('duplicate-item-description') || duplicateItemDescription);
  setBtnCloseDuplicateItem(document.getElementById('btn-close-duplicate-item') || btnCloseDuplicateItem);
  setBtnCancelDuplicateItem(document.getElementById('btn-cancel-duplicate-item') || btnCancelDuplicateItem);
  setBtnConfirmDuplicateItem(document.getElementById('btn-confirm-duplicate-item') || btnConfirmDuplicateItem);
  setDuplicateOptParents(document.getElementById('duplicate-opt-parents') || duplicateOptParents);
  setDuplicateOptChildren(document.getElementById('duplicate-opt-children') || duplicateOptChildren);
  setDuplicateOptInstructions(document.getElementById('duplicate-opt-instructions') || duplicateOptInstructions);
  setDuplicateOptPhotos(document.getElementById('duplicate-opt-photos') || duplicateOptPhotos);

  setHeaderDefaultBrand(document.getElementById('header-default-brand') || headerDefaultBrand);
  setHeaderItemReminder(document.getElementById('header-item-reminder') || headerItemReminder);
  setHeaderItemPn(document.getElementById('header-item-pn') || headerItemPn);
  setHeaderItemDesc(document.getElementById('header-item-desc') || headerItemDesc);
  setHeaderItemActions(document.getElementById('header-item-actions') || headerItemActions);

  if (typeof window !== 'undefined') {
    window.addEventListener('scroll', updateHeaderScrollState, { passive: true });
  }

  checkBackendHealth();
  
  const btnHamburger = document.getElementById('btn-hamburger');
  const hamburgerMenu = document.getElementById('hamburger-menu');
  if (btnHamburger && hamburgerMenu) {
    btnHamburger.addEventListener('click', (e) => {
      e.stopPropagation();
      hamburgerMenu.classList.toggle('open');
    });
    
    document.addEventListener('click', (e) => {
      if (!hamburgerMenu.contains(e.target) && e.target !== btnHamburger) {
        hamburgerMenu.classList.remove('open');
      }
    });
    
    const menuItemNested = document.getElementById('menu-item-nested');
    if (menuItemNested) {
      menuItemNested.addEventListener('click', (e) => {
        const path = window.location.pathname;
        if (path === '/' || path.endsWith('index.html') || path === '') {
          e.preventDefault();
          hamburgerMenu.classList.remove('open');
          setViewMode('nested');
        }
      });
    }

    const menuItemFlat = document.getElementById('menu-item-flat');
    if (menuItemFlat) {
      menuItemFlat.addEventListener('click', (e) => {
        const path = window.location.pathname;
        if (path === '/' || path.endsWith('index.html') || path === '') {
          e.preventDefault();
          hamburgerMenu.classList.remove('open');
          setViewMode('flat');
        }
      });
    }
  }

  const btnViewNested = document.getElementById('btn-view-nested');
  if (btnViewNested) {
    btnViewNested.addEventListener('click', () => {
      setViewMode('nested');
    });
  }

  const btnViewFlat = document.getElementById('btn-view-flat');
  if (btnViewFlat) {
    btnViewFlat.addEventListener('click', () => {
      setViewMode('flat');
    });
  }

  if (typeof window !== 'undefined' && window.location) {
    const urlParams = new URLSearchParams(window.location.search);
    if (urlParams.get('view') === 'flat') {
      setViewMode('flat', false);
    }
  }
  
  if (btnRefresh) btnRefresh.addEventListener('click', refreshData);
  
  // Unified Assembly Modal Event Listeners (with legacy support)
  const closeAssemblyBtns = [
    document.getElementById('btn-close-assembly'),
    document.getElementById('btn-close-add-child'),
    document.getElementById('btn-close-edit-assembly')
  ];
  closeAssemblyBtns.forEach(btn => {
    if (btn) btn.addEventListener('click', closeAssemblyModal);
  });

  const cancelAssemblyBtns = [
    document.getElementById('btn-cancel-assembly'),
    document.getElementById('btn-cancel-add-child'),
    document.getElementById('btn-cancel-edit-assembly')
  ];
  cancelAssemblyBtns.forEach(btn => {
    if (btn) btn.addEventListener('click', closeAssemblyModal);
  });

  const confirmAssemblyBtns = [
    document.getElementById('btn-confirm-assembly'),
    document.getElementById('btn-confirm-add-child'),
    document.getElementById('btn-save-edit-assembly')
  ];
  confirmAssemblyBtns.forEach(btn => {
    if (btn) btn.addEventListener('click', handleConfirmAssembly);
  });

  const deleteAssemblyBtns = [
    document.getElementById('btn-delete-assembly-relation'),
    document.getElementById('btn-delete-assembly')
  ];
  deleteAssemblyBtns.forEach(btn => {
    if (btn) btn.addEventListener('click', handleDeleteAssemblyRelation);
  });

  const parentAssemblySearches = [
    document.getElementById('assembly-parent-search')
  ];
  parentAssemblySearches.forEach(search => {
    if (search) search.addEventListener('input', renderAssemblyParentList);
  });

  const childAssemblySearches = [
    document.getElementById('assembly-child-search'),
    document.getElementById('add-child-search')
  ];
  childAssemblySearches.forEach(search => {
    if (search) search.addEventListener('input', renderAssemblyChildList);
  });

  const assemblyModals = [
    document.getElementById('assembly-modal'),
    document.getElementById('add-child-modal'),
    document.getElementById('edit-assembly-modal')
  ];
  assemblyModals.forEach(m => {
    if (m) {
      m.addEventListener('click', (e) => {
        if (e.target === m) closeAssemblyModal();
      });
    }
  });

  const btnChangeParent = document.getElementById('btn-change-parent');
  if (btnChangeParent) {
    btnChangeParent.addEventListener('click', () => {
      setAssemblySelectedParentId(null);
      updateSelectedParentDisplay();
      checkAssemblyConfirmState();
      if (assemblyParentSearch) {
        assemblyParentSearch.value = '';
        renderAssemblyParentList();
        assemblyParentSearch.focus();
      }
    });
  }

  const btnChangeChild = document.getElementById('btn-change-child');
  if (btnChangeChild) {
    btnChangeChild.addEventListener('click', () => {
      setAssemblySelectedChildId(null);
      updateSelectedChildDisplay();
      checkAssemblyConfirmState();
      if (assemblyChildSearch) {
        assemblyChildSearch.value = '';
        renderAssemblyChildList();
        assemblyChildSearch.focus();
      }
    });
  }

  // Relations Add Buttons inside Details View
  const btnAddContained = document.getElementById('btn-add-contained');
  const btnAddContaining = document.getElementById('btn-add-containing');
  if (btnAddContained) btnAddContained.addEventListener('click', () => openAssemblyModal({ parentId: currentItemId }));
  if (btnAddContaining) btnAddContaining.addEventListener('click', () => openAssemblyModal({ childId: currentItemId }));
  if (searchInput) {
    searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.keyCode === 13 || e.which === 13) {
        const val = (e.target && typeof e.target.value === 'string' ? e.target.value : (searchInput ? searchInput.value : '')).toLowerCase().trim();
        setSearchQuery(val);
        if (val.length > 0) {
          setIsExplicitSearch(true);
          setViewMode('flat', false);
          refreshData();
        } else {
          // Cleared — stay in Flat BOM view if already in flat mode
          setIsExplicitSearch(false);
          if (currentViewMode === 'flat') {
            renderFlatBomTable();
          } else {
            const isFilterActive = disabledCategories.size > 0 || disabledStates.size > 0;
            if (!isFilterActive) {
              refreshData();
            } else {
              applyFilterAndRender();
            }
          }
        }
      }
    });
  }

  // Search mode toggle (ALL / ANY)
  const btnSearchMode = document.getElementById('btn-search-mode');
  if (btnSearchMode) {
    btnSearchMode.textContent = 'ALL';
    btnSearchMode.addEventListener('click', () => {
      setSearchMode(searchMode === 'all' ? 'any' : 'all');
      btnSearchMode.textContent = searchMode.toUpperCase();
      btnSearchMode.classList.toggle('active', searchMode === 'any');
      // Re-apply filter on the currently loaded tree/flat items without re-fetching
      if (currentViewMode === 'flat') {
        renderFlatBomTable();
      } else if (searchQuery || disabledCategories.size > 0 || disabledStates.size > 0) {
        applyFilterAndRender();
      }
    });
  }
  
  // Create Item Modal Event Listeners
  if (btnAddItemTrigger) btnAddItemTrigger.addEventListener('click', openCreateItemModal);
  if (btnCloseCreateItem) btnCloseCreateItem.addEventListener('click', closeCreateItemModal);
  if (btnCancelCreateItem) btnCancelCreateItem.addEventListener('click', closeCreateItemModal);
  if (btnConfirmCreateItem) btnConfirmCreateItem.addEventListener('click', handleConfirmCreateItem);
  if (createItemModal) {
    createItemModal.addEventListener('click', (e) => {
      if (e.target === createItemModal) closeCreateItemModal();
    });
  }
  
  // Duplicate Item Modal Event Listeners
  if (btnDuplicate) btnDuplicate.addEventListener('click', openDuplicateItemModal);
  if (btnCloseDuplicateItem) btnCloseDuplicateItem.addEventListener('click', closeDuplicateItemModal);
  if (btnCancelDuplicateItem) btnCancelDuplicateItem.addEventListener('click', closeDuplicateItemModal);
  if (btnConfirmDuplicateItem) btnConfirmDuplicateItem.addEventListener('click', handleConfirmDuplicateItem);
  if (duplicateItemModal) {
    duplicateItemModal.addEventListener('click', (e) => {
      if (e.target === duplicateItemModal) closeDuplicateItemModal();
    });
  }
  
  // Gallery Overlay event listeners
  const galleryOverlay = document.getElementById('gallery-overlay');
  const btnCloseGalleryOverlay = document.getElementById('btn-close-gallery-overlay');
  const btnGalleryPrev = document.getElementById('btn-gallery-prev');
  const btnGalleryNext = document.getElementById('btn-gallery-next');

  if (btnCloseGalleryOverlay) {
    btnCloseGalleryOverlay.addEventListener('click', closeGalleryOverlay);
  }
  if (btnGalleryPrev) {
    btnGalleryPrev.addEventListener('click', () => navigateGallery(-1));
  }
  if (btnGalleryNext) {
    btnGalleryNext.addEventListener('click', () => navigateGallery(1));
  }
  if (galleryOverlay) {
    galleryOverlay.addEventListener('click', (e) => {
      if (e.target === galleryOverlay) closeGalleryOverlay();
    });
  }

  document.addEventListener('keydown', (e) => {
    if (galleryOverlay && galleryOverlay.style.display === 'flex') {
      if (e.key === 'ArrowRight') {
        navigateGallery(1);
      } else if (e.key === 'ArrowLeft') {
        navigateGallery(-1);
      } else if (e.key === 'Escape') {
        closeGalleryOverlay();
      }
    }
  });

  if (btnBack) btnBack.addEventListener('click', handleBackNavigation);
  if (btnRevert) btnRevert.addEventListener('click', revertChanges);
  if (btnSave) btnSave.addEventListener('click', saveChanges);
  
  // Legacy direct export button (if present)
  if (btnExportExcel) {
    btnExportExcel.addEventListener('click', () => {
      if (currentItemId) {
        const url = `${import.meta.env.VITE_API_URL || 'http://localhost:5000'}/api/bom/items/${currentItemId}/export`;
        window.open(url, '_blank');
      }
    });
  }

  // Reports dropdown menu toggle
  if (btnExportMenu && exportMenuDropdown) {
    btnExportMenu.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      exportMenuDropdown.classList.toggle('open');
    });

    document.addEventListener('click', (e) => {
      if (exportMenuDropdown && !exportMenuDropdown.contains(e.target) && e.target !== btnExportMenu) {
        exportMenuDropdown.classList.remove('open');
      }
    });
  }

  // Direct components export menu item
  if (menuExportDirect) {
    menuExportDirect.addEventListener('click', async (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (exportMenuDropdown) exportMenuDropdown.classList.remove('open');
      if (!currentItemId) return;
      try {
        const url = `${import.meta.env.VITE_API_URL || 'http://localhost:5000'}/api/bom/items/${currentItemId}/export`;
        const res = await fetch(url);
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new Error(errData.error || `Server error ${res.status}`);
        }
        const blob = await res.blob();
        const blobUrl = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = blobUrl;
        const contentDisposition = res.headers.get('Content-Disposition');
        let fileName = 'BOM_Export.xlsx';
        if (contentDisposition && contentDisposition.includes('filename=')) {
          const matches = /filename[^;=\n]*=((['"]).*?\2|[^;\n]*)/.exec(contentDisposition);
          if (matches != null && matches[1]) {
            fileName = matches[1].replace(/['"]/g, '');
          }
        }
        a.download = fileName;
        document.body.appendChild(a);
        a.click();
        window.URL.revokeObjectURL(blobUrl);
        a.remove();
        showToast('Direct components export downloaded!', 'success');
      } catch (err) {
        showToast(`Export failed: ${err.message}`, 'error');
      }
    });
  }

  // Inventory requirement report modal open
  if (menuExportInventory) {
    menuExportInventory.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (exportMenuDropdown) exportMenuDropdown.classList.remove('open');
      openInventoryReportModal();
    });
  }

  // Inventory report modal close handlers
  if (btnCloseInventoryReport) btnCloseInventoryReport.addEventListener('click', closeInventoryReportModal);
  if (btnCancelInventoryReport) btnCancelInventoryReport.addEventListener('click', closeInventoryReportModal);
  if (inventoryReportModal) {
    inventoryReportModal.addEventListener('click', (e) => {
      if (e.target === inventoryReportModal) closeInventoryReportModal();
    });
  }

  if (inputTargetBuildQty) {
    inputTargetBuildQty.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        if (btnConfirmInventoryReport) btnConfirmInventoryReport.click();
      }
    });
  }

  // Inventory report modal confirm download handler
  if (btnConfirmInventoryReport) {
    btnConfirmInventoryReport.addEventListener('click', async () => {
      if (!currentItemId) return;
      const rawQty = inputTargetBuildQty ? parseFloat(inputTargetBuildQty.value) : 1;
      const buildQty = isNaN(rawQty) || rawQty <= 0 ? 1 : rawQty;
      const origText = btnConfirmInventoryReport.innerHTML;
      btnConfirmInventoryReport.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Generating...';
      btnConfirmInventoryReport.disabled = true;

      try {
        const url = `${import.meta.env.VITE_API_URL || 'http://localhost:5000'}/api/bom/items/${currentItemId}/inventory-report?build_qty=${encodeURIComponent(buildQty)}`;
        const res = await fetch(url);
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new Error(errData.error || `Server error ${res.status}`);
        }
        const blob = await res.blob();
        const blobUrl = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = blobUrl;
        const contentDisposition = res.headers.get('Content-Disposition');
        let fileName = 'Inventory_Requirement_Report.xlsx';
        if (contentDisposition && contentDisposition.includes('filename=')) {
          const matches = /filename[^;=\n]*=((['"]).*?\2|[^;\n]*)/.exec(contentDisposition);
          if (matches != null && matches[1]) {
            fileName = matches[1].replace(/['"]/g, '');
          }
        }
        a.download = fileName;
        document.body.appendChild(a);
        a.click();
        window.URL.revokeObjectURL(blobUrl);
        a.remove();

        closeInventoryReportModal();
        showToast('Inventory requirement report downloaded!', 'success');
      } catch (err) {
        showToast(`Failed to generate report: ${err.message}`, 'error');
      } finally {
        btnConfirmInventoryReport.innerHTML = origText;
        btnConfirmInventoryReport.disabled = false;
      }
    });
  }
  
  if (inputDescription) {
    inputDescription.addEventListener('input', () => {
      checkChanges();
      const descVal = inputDescription.value.trim() || 'No description';
      const pnVal = titlePn ? titlePn.textContent : '';
      if (titleDesc) titleDesc.textContent = descVal;
      if (headerItemDesc) headerItemDesc.textContent = descVal;
      document.title = `${pnVal} - ${descVal}`;
    });
  }
  if (inputSource) inputSource.addEventListener('input', checkChanges);
  if (inputExternalPn) inputExternalPn.addEventListener('input', checkChanges);
  if (inputState) inputState.addEventListener('change', checkChanges);
  if (inputManufacturer) inputManufacturer.addEventListener('change', checkChanges);
  if (inputPurchaseUoM) inputPurchaseUoM.addEventListener('change', checkChanges);
  if (inputConsumptionUoM) inputConsumptionUoM.addEventListener('change', checkChanges);
  const btnEditManufacturer = document.getElementById('btn-edit-manufacturer');
  if (btnEditManufacturer) {
    btnEditManufacturer.addEventListener('click', () => {
      const mfgId = inputManufacturer ? inputManufacturer.value : '';
      if (mfgId) {
        window.location.href = `/manufacturers.html?id=${mfgId}`;
      } else {
        window.location.href = '/manufacturers.html';
      }
    });
  }
  if (inputPrice) {
    inputPrice.addEventListener('input', handleTotalPriceInput);
  }
  if (inputUnitPrice) {
    inputUnitPrice.addEventListener('input', handleUnitPriceInput);
  }
  if (inputLotSize) {
    inputLotSize.addEventListener('input', handleLotSizeInput);
  }
  if (inputPurchaseUoM) {
    inputPurchaseUoM.addEventListener('change', () => {
      updatePriceDisplay();
      checkChanges();
    });
  }
  if (inputSourcedBy) inputSourcedBy.addEventListener('change', checkChanges);
  if (inputNotes) inputNotes.addEventListener('input', checkChanges);
  if (inputBlackbox) inputBlackbox.addEventListener('change', checkChanges);
  if (inputPurchaseKit) inputPurchaseKit.addEventListener('change', checkChanges);
  
  const btnUploadDatasheet = document.getElementById('btn-upload-datasheet');
  const inputDatasheetFile = document.getElementById('input-datasheet-file');
  if (btnUploadDatasheet && inputDatasheetFile) {
    btnUploadDatasheet.addEventListener('click', () => {
      inputDatasheetFile.click();
    });
    inputDatasheetFile.addEventListener('change', async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      try {
        showToast('Uploading PDF...');
        const uploadedFile = await uploadDatasheet(file);
        currentDatasheets.push(uploadedFile);
        renderDatasheetsList();
        checkChanges();
        showToast('Datasheet uploaded successfully.');
      } catch (err) {
        showToast(err.message, 'error');
      } finally {
        inputDatasheetFile.value = '';
      }
    });
  }

  if (inputPhotoFile) {
    inputPhotoFile.addEventListener('change', async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      try {
        showToast('Uploading photo...');
        const uploadedFile = await uploadDatasheet(file);
        currentImages.push(uploadedFile);
        renderGallery();
        checkChanges();
        showToast('Photo uploaded successfully.');
      } catch (err) {
        showToast(err.message, 'error');
      } finally {
        inputPhotoFile.value = '';
      }
    });
  }

  let dragCounter = 0;
  window.addEventListener('dragenter', (e) => {
    e.preventDefault();
    if (!currentItemId) return;
    dragCounter++;
    if (dragCounter === 1) {
      if (dragDropOverlay) {
        dragDropOverlay.style.display = 'flex';
        dragDropOverlay.offsetHeight; // force reflow
        dragDropOverlay.classList.add('active');
      }
    }
  });

  window.addEventListener('dragover', (e) => {
    e.preventDefault();
  });

  window.addEventListener('dragleave', (e) => {
    e.preventDefault();
    if (!currentItemId) return;
    dragCounter--;
    if (dragCounter === 0) {
      if (dragDropOverlay) {
        dragDropOverlay.classList.remove('active');
        setTimeout(() => {
          if (dragCounter === 0) {
            dragDropOverlay.style.display = 'none';
          }
        }, 300);
      }
    }
  });

  window.addEventListener('drop', async (e) => {
    e.preventDefault();
    if (!currentItemId) return;
    dragCounter = 0;
    if (dragDropOverlay) {
      dragDropOverlay.classList.remove('active');
      dragDropOverlay.style.display = 'none';
    }
    const files = Array.from(e.dataTransfer.files);
    if (files.length === 0) return;
    await handleDroppedFiles(files);
  });


  // Recategorize modal event listeners
  const btnEditCategory = document.getElementById('btn-edit-category');
  const recategorizeModal = document.getElementById('recategorize-modal');
  const btnCloseRecategorize = document.getElementById('btn-close-recategorize');
  const btnCancelRecategorize = document.getElementById('btn-cancel-recategorize');
  const btnConfirmRecategorize = document.getElementById('btn-confirm-recategorize');
  const recategorizeCategorySelect = document.getElementById('recategorize-category');

  if (btnEditCategory) {
    btnEditCategory.addEventListener('click', openRecategorizeModal);
  }
  const closeRecategorizeModal = () => {
    if (recategorizeModal) {
      recategorizeModal.classList.remove('open');
      setTimeout(() => { recategorizeModal.style.display = 'none'; }, 300);
    }
  };
  if (btnCloseRecategorize) btnCloseRecategorize.addEventListener('click', closeRecategorizeModal);
  if (btnCancelRecategorize) btnCancelRecategorize.addEventListener('click', closeRecategorizeModal);
  if (recategorizeModal) {
    recategorizeModal.addEventListener('click', (e) => {
      if (e.target === recategorizeModal) closeRecategorizeModal();
    });
  }
  if (recategorizeCategorySelect) {
    recategorizeCategorySelect.addEventListener('change', () => {
      updateRecategorizePreview();
    });
  }
  if (btnConfirmRecategorize) {
    btnConfirmRecategorize.addEventListener('click', handleConfirmRecategorize);
  }

  ensureManufacturersLoaded();
  
  if (btnFilter) {
    btnFilter.addEventListener('click', () => {
      if (filterDrawer) filterDrawer.classList.add('open');
    });
  }
  
  if (btnCloseDrawer) {
    btnCloseDrawer.addEventListener('click', () => {
      if (filterDrawer) {
        filterDrawer.classList.remove('open');
        refreshData();
      }
    });
  }
  
  if (drawerOverlay) {
    drawerOverlay.addEventListener('click', () => {
      if (filterDrawer) {
        filterDrawer.classList.remove('open');
        refreshData();
      }
    });
  }
  

  
  window.addEventListener('hashchange', handleRouting);

  // Phone layout (touch screens under 1024 px, any window under 600 px). Turning a phone
  // into desktop width (unfolding, rotating) loads the desktop tree the first time.
  initPhone();
  onPhoneModeChange((on) => {
    if (!on && bomExplorerView && bomExplorerView.style.display !== 'none' && rawTree.length === 0) refreshData();
    if (on) showPhoneExplorerIfVisible();
  });
  
  window.addEventListener('beforeunload', (e) => {
    if (hasUnsavedChanges()) {
      e.preventDefault();
      e.returnValue = 'You have unsaved changes. Are you sure you want to leave?';
      return e.returnValue;
    }
  });

  document.addEventListener('click', (e) => {
    if (!e.target || !e.target.closest || !e.target.closest('.tree-row')) {
      const openRows = document.querySelectorAll('.tree-row.menu-open');
      openRows.forEach(r => r.classList.remove('menu-open'));
    }
  });

  await handleRouting();

  setInterval(checkBackendHealth, 15000);
}


if (typeof document !== 'undefined') {
  document.addEventListener('DOMContentLoaded', () => {
    init();
    initInstructionEventListeners();
    initProductionRequirements();
    initTbdButton();
  });
}


export {
  updateHeaderItemReminder,
  updateHeaderScrollState,
  resetSearchState,
  sortTreeNodesRecursively,
  filterNode,
  disabledCategories,
  categoryRules,
  applyFilterAndRender,
  ensureManufacturersLoaded,
  populateManufacturersDropdown,
  renderDatasheetsList,
  currentDatasheets,
  currentImages,
  currentInstructionSteps,
  currentActionItems,
  allItems,
  isFlatItemsLoaded,
  setIsFlatItemsLoaded,
  manufacturers,
  originalData,
  hasUnsavedChanges,
  saveChanges,
  revertChanges,
  setCurrentItemId,
  renderGallery,
  handleDroppedFiles,
  showConfirmModal,
  ensureAllItemsLoaded,
  showItemPage,
  init,
  renderRevisionTags,
  openAddChildModal,
  renderAddChildList,
  selectChildItem,
  handleConfirmAddChild,
  openEditAssemblyModal,
  handleSaveEditAssembly,
  handleDeleteAssembly,
  disabledStates,
  STATE_COLORS,
  renderDrawerStates,
  renderDrawerStructural,
  openCreateItemModal,
  closeCreateItemModal,
  handleConfirmCreateItem,
  renderItemRelations,
  createRelationRowElement,
  handleSeverRelation,
  openAssemblyModal,
  closeAssemblyModal,
  updateSelectedParentDisplay,
  updateSelectedChildDisplay,
  checkAssemblyConfirmState,
  renderAssemblyParentList,
  renderAssemblyChildList,
  isItemEolOrDeprecated,
  handleConfirmAssembly,
  handleDeleteAssemblyRelation,
  openGalleryOverlay,
  closeGalleryOverlay,
  navigateGallery,
  openRecategorizeModal,
  updateRecategorizePreview,
  handleConfirmRecategorize,
  evaluateInstructionText,
  updateStepTextPreview,
  loadInstructionSetsForItem,
  openAssemblyInstructionsView,
  renderInstructionSetDetailsView,
  openInstructionStepModal,
  initInstructionEventListeners,
  addItemRevision,
  showToast,
  showLoadingToast,
  refreshData,
  loadDefaultView,
  applyStructuralFilter,
  renderBatchButton,
  renderDrawerCategories,
  initItemPicker,
  openItemPicker,
  closeItemPicker,
  selectItemInPicker,
  setButtonLoading,
  withBusy,
  itemMatchesQuery,
  nodeMatchesQuery,
  getSearchMode,
  setSearchMode,
  getFilterHasParents,
  setFilterHasParents,
  getFilterHasChildren,
  setFilterHasChildren,
  openDuplicateItemModal,
  closeDuplicateItemModal,
  handleConfirmDuplicateItem,
  openInventoryReportModal,
  closeInventoryReportModal,
  getViewMode,
  setViewMode,
  renderFlatBomTable,
  renderFlatBomRow,
  getParentAssemblyCount,
  updateParentCounts,
  filteredTree,
  rawTree,
  renderTreeTable,
  hasNumericChar,
  isDirectPnOrSearchHelperMatch,
  compareItemsWithDirectMatchPriority,
  handleTotalPriceInput,
  handleUnitPriceInput,
  handleLotSizeInput,
  applyRevisionTagStateColor,
  getStateColor,
  getItemState,
  formatPriceNumber,
  getRevisionsForPN
};
