import { deleteAssembly, fetchItem, updateItem, uploadDatasheet } from '../api.js';
import { escapeHtml } from '../escape.js';
import { openRevisionDialog } from '../revision-dialog.js';
import { canonicalStateName } from '../states.js';
import { openAssemblyModal } from './assembly-modal.js';
import { ensureAllItemsLoaded, ensureManufacturersLoaded, ensureRulesLoaded, ensureUoMsLoaded } from './data.js';
import {
  bomExplorerView, btnRevert, btnSave, effectiveUnitPriceDisplay, galleryContainer, headerDefaultBrand,
  headerItemActions, headerItemDesc, headerItemPn, headerItemReminder, inputBlackbox, inputConsumptionUoM,
  inputDescription, inputExternalPn, inputLotSize, inputManufacturer, inputNotes, inputPrice,
  inputPurchaseKit, inputPurchaseUoM, inputSource, inputSourcedBy, inputState, inputUnitPrice,
  itemCategory, itemDetailsView, itemNotes, itemPartNumber, itemPnTag, itemRevision,
  itemSourcedBy, itemState, lastPriceEdited, lotSizeError, priceUomLabel, problemsAlertBox,
  problemsList, revisionTagsContainer, setLastPriceEdited, titleDesc, titlePn
} from './dom.js';
import { loadProductionRequirements } from './production-requirements.js';
import { navigateToItem } from './router.js';
import { refreshTbdSummary, renderItemTbdBadges } from './tbd.js';
import {
  allItems, categoryRules, currentDatasheets, currentGalleryIndex, currentImages, currentItem,
  currentItemId, isBusy, manufacturers, originalData, setCurrentDatasheets, setCurrentGalleryIndex,
  setCurrentImages, setCurrentItem, setCurrentItemId, setIsBusy, setIsFlatItemsLoaded, setOriginalData,
  uoms
} from './state.js';
import { applyRevisionTagStateColor, getItemState } from './tree.js';
import { showConfirmModal, showLoadingToast, showToast, withBusy } from './ui.js';
import { loadInstructionSetsForItem } from './wi-editor.js';
// Item page: details form, unsaved changes, prices, files, gallery, relations and revisions.

export function formatPriceNumber(num) {
  if (num === null || num === undefined || isNaN(num)) return '';
  const rounded = Number(Math.round(num + 'e+6') + 'e-6');
  return String(rounded);
}

export function handleTotalPriceInput() {
  setLastPriceEdited('total');
  const totalVal = inputPrice ? inputPrice.value.trim() : '';
  const lotVal = inputLotSize ? inputLotSize.value.trim() : '1';
  const lotNum = parseFloat(lotVal);

  if (inputUnitPrice) {
    if (totalVal === '' || isNaN(parseFloat(totalVal))) {
      inputUnitPrice.value = '';
    } else if (!isNaN(lotNum) && lotNum > 0) {
      const unitVal = parseFloat(totalVal) / lotNum;
      inputUnitPrice.value = formatPriceNumber(unitVal);
    }
  }
  updatePriceDisplay();
  checkChanges();
}

export function handleUnitPriceInput() {
  setLastPriceEdited('unit');
  const unitVal = inputUnitPrice ? inputUnitPrice.value.trim() : '';
  const lotVal = inputLotSize ? inputLotSize.value.trim() : '1';
  const lotNum = parseFloat(lotVal);

  if (inputPrice) {
    if (unitVal === '' || isNaN(parseFloat(unitVal))) {
      inputPrice.value = '';
    } else if (!isNaN(lotNum) && lotNum > 0) {
      const totalVal = parseFloat(unitVal) * lotNum;
      inputPrice.value = formatPriceNumber(totalVal);
    }
  }
  updatePriceDisplay();
  checkChanges();
}

export function handleLotSizeInput() {
  const lotVal = inputLotSize ? inputLotSize.value.trim() : '';
  const lotNum = parseFloat(lotVal);
  const isInvalid = lotVal === '' || isNaN(lotNum) || lotNum <= 0;

  if (inputLotSize) {
    if (isInvalid) {
      inputLotSize.classList.add('is-invalid');
    } else {
      inputLotSize.classList.remove('is-invalid');
    }
  }

  if (lotSizeError) {
    lotSizeError.style.display = isInvalid ? 'block' : 'none';
  }

  if (!isInvalid) {
    if (lastPriceEdited === 'unit') {
      const unitVal = inputUnitPrice ? inputUnitPrice.value.trim() : '';
      if (unitVal !== '' && !isNaN(parseFloat(unitVal))) {
        if (inputPrice) inputPrice.value = formatPriceNumber(parseFloat(unitVal) * lotNum);
      }
    } else {
      const totalVal = inputPrice ? inputPrice.value.trim() : '';
      if (totalVal !== '' && !isNaN(parseFloat(totalVal))) {
        if (inputUnitPrice) inputUnitPrice.value = formatPriceNumber(parseFloat(totalVal) / lotNum);
      }
    }
  }

  updatePriceDisplay();
  checkChanges();
}

export function hasUnsavedChanges() {
  if (!currentItemId) return false;
  const descVal = inputDescription ? inputDescription.value.trim() : '';
  const srcVal = inputSource ? inputSource.value.trim() : '';
  const extPnVal = inputExternalPn ? inputExternalPn.value.trim() : '';
  const stateVal = inputState ? inputState.value : 'Unknown';
  const mfgVal = inputManufacturer ? inputManufacturer.value : '';
  const purUoMVal = inputPurchaseUoM ? inputPurchaseUoM.value : '';
  const conUoMVal = inputConsumptionUoM ? inputConsumptionUoM.value : '';
  const priceVal = inputPrice ? inputPrice.value.trim() : '';
  const lotSizeVal = inputLotSize ? inputLotSize.value.trim() : '';
  const sourcedByVal = inputSourcedBy ? inputSourcedBy.value : 'TBD';
  const notesVal = inputNotes ? inputNotes.value.trim() : '';
  const blackboxVal = inputBlackbox ? inputBlackbox.checked : false;
  const purchaseKitVal = inputPurchaseKit ? inputPurchaseKit.checked : false;
  
  const datasheetsChanged = JSON.stringify(currentDatasheets.map(d => d.name)) !== JSON.stringify((originalData.datasheets || []).map(d => d.name));
  const imagesChanged = JSON.stringify(currentImages.map(img => img.name)) !== JSON.stringify((originalData.images || []).map(img => img.name));
  
  const priceDiff = parseFloat(priceVal) !== parseFloat(originalData.price);
  const priceChanged = (isNaN(parseFloat(priceVal)) && isNaN(parseFloat(originalData.price))) ? false : priceDiff;

  const curLot = lotSizeVal !== '' ? parseFloat(lotSizeVal) : 1;
  const origLot = (originalData.lotSize !== null && originalData.lotSize !== undefined && originalData.lotSize !== '') ? parseFloat(originalData.lotSize) : 1;
  const lotSizeChanged = curLot !== origLot;

  return descVal !== originalData.description ||
         srcVal !== originalData.source ||
         extPnVal !== originalData.externalPn ||
         stateVal !== originalData.state ||
         String(mfgVal) !== String(originalData.manufacturerId || '') ||
         String(purUoMVal) !== String(originalData.purchaseUoM || '') ||
         String(conUoMVal) !== String(originalData.consumptionUoM || '') ||
         priceChanged ||
         lotSizeChanged ||
         sourcedByVal !== originalData.sourcedBy ||
         notesVal !== originalData.notes ||
         blackboxVal !== !!originalData.blackbox ||
         purchaseKitVal !== !!originalData.purchaseKit ||
         datasheetsChanged ||
         imagesChanged;
}

export function checkChanges() {
  const lotVal = inputLotSize ? inputLotSize.value.trim() : '1';
  const lotNum = parseFloat(lotVal);
  const isLotInvalid = lotVal === '' || isNaN(lotNum) || lotNum <= 0;

  if (isLotInvalid) {
    if (inputLotSize) inputLotSize.classList.add('is-invalid');
    if (lotSizeError) lotSizeError.style.display = 'block';
    if (btnSave) btnSave.disabled = true;
    if (btnRevert) btnRevert.disabled = !hasUnsavedChanges();
    return;
  } else {
    if (inputLotSize) inputLotSize.classList.remove('is-invalid');
    if (lotSizeError) lotSizeError.style.display = 'none';
  }

  const changed = hasUnsavedChanges();
  if (btnSave) btnSave.disabled = !changed;
  if (btnRevert) btnRevert.disabled = !changed;
}

export function updateHeaderItemReminder(pn, desc) {
  if (headerItemPn) headerItemPn.textContent = pn || '';
  if (headerItemDesc) headerItemDesc.textContent = desc || '';
}

export function updateHeaderScrollState() {
  if (itemDetailsView && itemDetailsView.style.display !== 'none') {
    const scrollPos = typeof window !== 'undefined' ? window.scrollY : 0;
    const isScrolled = scrollPos > 80;
    if (headerDefaultBrand) headerDefaultBrand.style.display = isScrolled ? 'none' : 'flex';
    if (headerItemReminder) headerItemReminder.style.display = isScrolled ? 'flex' : 'none';
    if (headerItemActions) headerItemActions.style.display = 'flex';
  } else {
    if (headerDefaultBrand) headerDefaultBrand.style.display = 'flex';
    if (headerItemReminder) headerItemReminder.style.display = 'none';
    if (headerItemActions) headerItemActions.style.display = 'none';
  }
}

export async function showItemPage(itemId) {
  setCurrentItemId(itemId);
  if (bomExplorerView) bomExplorerView.style.display = 'none';
  if (itemDetailsView) itemDetailsView.style.display = 'block';
  
  if (inputDescription) inputDescription.value = '';
  if (inputSource) inputSource.value = '';
  if (galleryContainer) galleryContainer.innerHTML = '<div class="gallery-placeholder">Loading item details...</div>';
  if (problemsAlertBox) problemsAlertBox.style.display = 'none';
  renderItemTbdBadges(null);
  if (btnSave) btnSave.disabled = true;
  if (btnRevert) btnRevert.disabled = true;

  updateHeaderScrollState();

  const loadingToast = showLoadingToast('Loading item data from Baserow...', 25);

  try {
    const item = await fetchItem(itemId);
    setCurrentItem(item);
    if (item && item.id) {
      const idx = allItems.findIndex(i => i.id === item.id);
      if (idx >= 0) allItems[idx] = { ...allItems[idx], ...item };
      else allItems.push(item);
    }
    if (loadingToast) loadingToast.updateProgress(50, 'Loading manufacturers...');
    
    const fullPnStr = item["Full PN"] || item["Part Number"] || 'N/A';
    const descStr = item["Item description"] || 'No description';
    
    if (titlePn) titlePn.textContent = fullPnStr;
    if (titleDesc) titleDesc.textContent = descStr;
    document.title = `${fullPnStr} - ${descStr}`;
    updateHeaderItemReminder(fullPnStr, descStr);
    updateHeaderScrollState();
    
    if (itemPartNumber) itemPartNumber.textContent = item["Part Number"] || 'N/A';
    if (itemPnTag) {
      const pnTag = item["pn_tag"];
      if (pnTag && pnTag.name) {
        itemPnTag.textContent = pnTag.name;
        itemPnTag.style.borderColor = pnTag.color;
        itemPnTag.style.color = pnTag.color;
        itemPnTag.style.backgroundColor = `${pnTag.color}15`;
        itemPnTag.style.display = 'inline-block';
      } else {
        itemPnTag.style.display = 'none';
      }
    }
    if (itemRevision) itemRevision.textContent = item["Revision"] || 'N/A';
    
    const sourcedByObj = item["Sourced By"];
    if (itemSourcedBy) itemSourcedBy.textContent = sourcedByObj ? sourcedByObj.value : 'N/A';
    
    const stateObj = item["State"];
    if (itemState) {
      let displayState = 'N/A';
      if (stateObj) {
        if (Array.isArray(stateObj)) {
          displayState = (stateObj[0] && stateObj[0].value) ? stateObj[0].value : 'N/A';
        } else if (typeof stateObj === 'object') {
          displayState = stateObj.value || 'N/A';
        } else {
          displayState = String(stateObj);
        }
      }
      itemState.textContent = canonicalStateName(displayState);
    }
    
    if (itemNotes) itemNotes.textContent = item["Notes"] || 'No notes available.';
    
    await ensureManufacturersLoaded();
    await ensureUoMsLoaded();
    if (loadingToast) loadingToast.updateProgress(75, 'Loading related items...');

    await ensureAllItemsLoaded();
    await ensureRulesLoaded();

    if (itemCategory) {
      const pnCatList = item["PN Category"] || [];
      if (pnCatList && pnCatList.length > 0) {
        const prefix = pnCatList[0].value;
        const rule = categoryRules[prefix];
        if (rule) {
          itemCategory.textContent = `${prefix} - ${rule.name || 'Unknown'}`;
        } else {
          itemCategory.textContent = prefix || 'N/A';
        }
      } else {
        itemCategory.textContent = 'N/A';
      }
    }
    
    let originalState = 'Unknown';
    if (stateObj) {
      if (Array.isArray(stateObj)) {
        originalState = (stateObj[0] && stateObj[0].value) ? stateObj[0].value : 'Unknown';
      } else if (typeof stateObj === 'object') {
        originalState = stateObj.value || 'Unknown';
      } else {
        originalState = String(stateObj);
      }
    }

    const validUoms = (uoms || []).filter(u => u && u.Name && u.Name.trim() !== '');
    const pieceUom = validUoms.find(u => u.Name && (u.Name.toLowerCase() === 'piece' || (u.Symbol && u.Symbol.toLowerCase() === 'pcs'))) || validUoms[0];
    const defaultUomId = pieceUom ? pieceUom.id : '';

    const purUoMId = (item["Purchase UoM"] && item["Purchase UoM"].length > 0) ? item["Purchase UoM"][0].id : defaultUomId;
    const conUoMId = (item["Consumption UoM"] && item["Consumption UoM"].length > 0) ? item["Consumption UoM"][0].id : defaultUomId;

    setOriginalData({
      fullPn: item["Full PN"] || item["Part Number"] || 'N/A',
      description: item["Item description"] || '',
      source: item["Source URL"] || '',
      externalPn: item["External Part Number"] || '',
      state: canonicalStateName(originalState),
      manufacturerId: (item["Manufacturer"] && item["Manufacturer"].length > 0) ? item["Manufacturer"][0].id : '',
      purchaseUoM: purUoMId,
      consumptionUoM: conUoMId,
      // 0 or no price means TBD (not known yet), never free: the field shows empty with a "TBD" placeholder.
      price: item["Price per unit"] !== null && item["Price per unit"] !== undefined && item["Price per unit"] !== '' && parseFloat(item["Price per unit"]) > 0 ? parseFloat(item["Price per unit"]) : null,
      lotSize: item["Lot Size"] !== null && item["Lot Size"] !== undefined && item["Lot Size"] !== '' ? parseFloat(item["Lot Size"]) : 1,
      sourcedBy: item["Sourced By"] ? item["Sourced By"].value : 'TBD',
      notes: item["Notes"] || '',
      blackbox: !!item["Blackbox"],
      purchaseKit: !!item["Purchase Kit"],
      datasheets: item["Datasheet"] || [],
      images: item["Image"] || []
    });
    
    if (inputDescription) inputDescription.value = originalData.description;
    if (inputSource) inputSource.value = originalData.source;
    if (inputExternalPn) inputExternalPn.value = originalData.externalPn;
    if (inputState) inputState.value = originalData.state;
    if (inputManufacturer) inputManufacturer.value = originalData.manufacturerId;
    if (inputPurchaseUoM) {
      populateUoMDropdown(inputPurchaseUoM);
      inputPurchaseUoM.value = originalData.purchaseUoM || defaultUomId;
    }
    if (inputConsumptionUoM) {
      populateUoMDropdown(inputConsumptionUoM);
      inputConsumptionUoM.value = originalData.consumptionUoM || defaultUomId;
    }
    if (inputPrice) inputPrice.value = originalData.price !== null ? formatPriceNumber(parseFloat(originalData.price)) : '';
    if (inputLotSize) inputLotSize.value = (originalData.lotSize !== null && originalData.lotSize !== undefined) ? originalData.lotSize : 1;
    if (inputUnitPrice) {
      const p = originalData.price !== null ? parseFloat(originalData.price) : null;
      const l = (originalData.lotSize !== null && originalData.lotSize !== undefined) ? parseFloat(originalData.lotSize) : 1;
      if (p !== null && !isNaN(p) && l > 0) {
        inputUnitPrice.value = formatPriceNumber(p / l);
      } else {
        inputUnitPrice.value = '';
      }
    }
    if (inputLotSize) inputLotSize.classList.remove('is-invalid');
    if (lotSizeError) lotSizeError.style.display = 'none';
    setLastPriceEdited('unit');
    updatePriceDisplay();
    if (inputSourcedBy) inputSourcedBy.value = originalData.sourcedBy;
    if (inputNotes) inputNotes.value = originalData.notes;
    if (inputBlackbox) inputBlackbox.checked = originalData.blackbox;
    if (inputPurchaseKit) inputPurchaseKit.checked = originalData.purchaseKit;
    
    setCurrentDatasheets([...(originalData.datasheets || [])]);
    renderDatasheetsList();
    
    setCurrentImages([...(originalData.images || [])]);
    renderGallery();
    
    renderRevisionTags(item);
    
    if (problemsAlertBox && problemsList) {
      problemsList.innerHTML = '';
      const problems = item["problems"] || [];
      const details = item["problem_details"] || [];
      if (problems.length > 0) {
        problems.forEach((prob, i) => {
          const li = document.createElement('li');
          const d = details.find(x => x && x.name === prob) || details[i];
          li.textContent = d && d.detail ? `${prob}: ${d.detail}` : prob;
          problemsList.appendChild(li);
        });
        problemsAlertBox.style.display = 'flex';
      } else {
        problemsAlertBox.style.display = 'none';
      }
    }
    
    renderItemTbdBadges(item.tbd);
    renderItemRelations(item);
    loadProductionRequirements(itemId); // not awaited: the card fills in on its own
    if (inputBlackbox) inputBlackbox.checked = !!item.Blackbox;
    if (inputPurchaseKit) inputPurchaseKit.checked = !!item["Purchase Kit"];
    await loadInstructionSetsForItem(itemId);

    if (loadingToast) loadingToast.complete('Item data loaded.');
  } catch (error) {
    if (loadingToast) loadingToast.dismiss();
    showToast(error.message, 'error');
  }
}

export function revertChanges() {
  if (inputDescription) inputDescription.value = originalData.description;
  if (inputSource) inputSource.value = originalData.source;
  if (inputExternalPn) inputExternalPn.value = originalData.externalPn;
  if (inputState) inputState.value = originalData.state;
  if (inputManufacturer) inputManufacturer.value = originalData.manufacturerId;
  if (inputPurchaseUoM) inputPurchaseUoM.value = originalData.purchaseUoM || '';
  if (inputConsumptionUoM) inputConsumptionUoM.value = originalData.consumptionUoM || '';
  if (inputPrice) inputPrice.value = originalData.price !== null ? formatPriceNumber(parseFloat(originalData.price)) : '';
  if (inputLotSize) inputLotSize.value = (originalData.lotSize !== null && originalData.lotSize !== undefined) ? originalData.lotSize : 1;
  if (inputUnitPrice) {
    const p = originalData.price !== null ? parseFloat(originalData.price) : null;
    const l = (originalData.lotSize !== null && originalData.lotSize !== undefined) ? parseFloat(originalData.lotSize) : 1;
    if (p !== null && !isNaN(p) && l > 0) {
      inputUnitPrice.value = formatPriceNumber(p / l);
    } else {
      inputUnitPrice.value = '';
    }
  }
  if (inputLotSize) inputLotSize.classList.remove('is-invalid');
  if (lotSizeError) lotSizeError.style.display = 'none';
  setLastPriceEdited('unit');
  updatePriceDisplay();
  if (inputSourcedBy) inputSourcedBy.value = originalData.sourcedBy;
  if (inputNotes) inputNotes.value = originalData.notes;
  if (inputBlackbox) inputBlackbox.checked = originalData.blackbox;
  if (inputPurchaseKit) inputPurchaseKit.checked = originalData.purchaseKit;
  
  if (titleDesc) titleDesc.textContent = originalData.description || 'No description';
  if (headerItemDesc) headerItemDesc.textContent = originalData.description || 'No description';
  document.title = `${originalData.fullPn || 'N/A'} - ${originalData.description || 'No description'}`;

  setCurrentDatasheets([...(originalData.datasheets || [])]);
  renderDatasheetsList();
  
  setCurrentImages([...(originalData.images || [])]);
  renderGallery();
  
  checkChanges();
  showToast('Changes reverted to original values.');
}

export async function saveChanges() {
  if (!currentItemId) return;
  await withBusy(btnSave, async () => {
    const descVal = inputDescription ? inputDescription.value.trim() : '';
    const srcVal = inputSource ? inputSource.value.trim() : '';
    const extPnVal = inputExternalPn ? inputExternalPn.value.trim() : '';
    const stateVal = inputState ? inputState.value : 'Unknown';
    const mfgVal = inputManufacturer && inputManufacturer.value ? [parseInt(inputManufacturer.value, 10)] : [];
    const purUoM = inputPurchaseUoM && inputPurchaseUoM.value ? [parseInt(inputPurchaseUoM.value, 10)] : [];
    const conUoM = inputConsumptionUoM && inputConsumptionUoM.value ? [parseInt(inputConsumptionUoM.value, 10)] : [];
    // Empty or 0 is saved as no price (TBD), never as a $0 price.
    const parsedPrice = inputPrice && inputPrice.value.trim() !== '' ? parseFloat(inputPrice.value) : null;
    const priceVal = parsedPrice !== null && !isNaN(parsedPrice) && parsedPrice > 0 ? parsedPrice : null;
    const lotSizeVal = inputLotSize && inputLotSize.value.trim() !== '' ? parseFloat(inputLotSize.value) : 1;
    if (isNaN(lotSizeVal) || lotSizeVal <= 0) {
      showToast('Amount in LOT must be greater than 0', 'error');
      return;
    }
    const sourcedByVal = inputSourcedBy ? inputSourcedBy.value : 'TBD';
    const notesVal = inputNotes ? inputNotes.value.trim() : '';

    try {
      showToast('Saving changes to Baserow...');

      await updateItem(currentItemId, {
        "Item description": descVal,
        "Source URL": srcVal,
        "External Part Number": extPnVal,
        "State": stateVal,
        "Manufacturer": mfgVal,
        "Purchase UoM": purUoM,
        "Consumption UoM": conUoM,
        "Price per unit": priceVal,
        "Lot Size": lotSizeVal,
        "Sourced By": sourcedByVal,
        "Notes": notesVal,
        "Datasheet": currentDatasheets,
        "Image": currentImages,
        "Blackbox": inputBlackbox ? inputBlackbox.checked : false,
        "Purchase Kit": inputPurchaseKit ? inputPurchaseKit.checked : false
      });

      setOriginalData({
        description: descVal,
        source: srcVal,
        externalPn: extPnVal,
        state: stateVal,
        manufacturerId: inputManufacturer ? inputManufacturer.value : '',
        purchaseUoM: inputPurchaseUoM ? inputPurchaseUoM.value : '',
        consumptionUoM: inputConsumptionUoM ? inputConsumptionUoM.value : '',
        price: priceVal,
        lotSize: lotSizeVal,
        sourcedBy: sourcedByVal,
        notes: notesVal,
        blackbox: inputBlackbox ? inputBlackbox.checked : false,
        purchaseKit: inputPurchaseKit ? inputPurchaseKit.checked : false,
        datasheets: [...currentDatasheets],
        images: [...currentImages]
      });

      checkChanges();
      showToast('Item saved successfully.');
      refreshTbdSummary(); // not awaited: the toolbar count updates on its own

      await showItemPage(currentItemId);
    } catch (error) {
      showToast(error.message, 'error');
    }
  }, '<i class="fa-solid fa-spinner fa-spin"></i> Saving...');
}

export function populateUoMDropdown(selectElement, allowItemDefault = false) {
  if (!selectElement) return;
  const currentVal = selectElement.value;
  selectElement.innerHTML = '';
  if (allowItemDefault) {
    const defaultOpt = document.createElement('option');
    defaultOpt.value = '';
    defaultOpt.textContent = 'Default (From Item)';
    selectElement.appendChild(defaultOpt);
  }
  const validUoms = (uoms || []).filter(u => u && u.Name && u.Name.trim() !== '');
  const pieceUom = validUoms.find(u => u.Name && (u.Name.toLowerCase() === 'piece' || (u.Symbol && u.Symbol.toLowerCase() === 'pcs'))) || validUoms[0];

  validUoms.forEach(uom => {
    const opt = document.createElement('option');
    opt.value = uom.id;
    const sym = uom.Symbol ? ` (${uom.Symbol})` : '';
    opt.textContent = `${uom.Name}${sym}`;
    selectElement.appendChild(opt);
  });

  if (currentVal && (allowItemDefault && currentVal === '' || validUoms.some(u => String(u.id) === String(currentVal)))) {
    selectElement.value = currentVal;
  } else if (!allowItemDefault && pieceUom) {
    selectElement.value = pieceUom.id;
  }
}

export function getUomMultiplier(uomId) {
  if (!uoms || !uomId) return 1.0;
  const u = uoms.find(u => String(u.id) === String(uomId));
  if (u && u["Multiplier to Base"]) {
    return parseFloat(u["Multiplier to Base"]) || 1.0;
  }
  return 1.0;
}

export function updatePriceDisplay() {
  if (!priceUomLabel && !effectiveUnitPriceDisplay) return;

  let uomName = 'Piece';
  let uomSymbol = 'pcs';
  if (inputPurchaseUoM && inputPurchaseUoM.value) {
    const selectedUomId = inputPurchaseUoM.value;
    const found = (uoms || []).find(u => String(u.id) === String(selectedUomId));
    if (found) {
      uomName = found.Name || 'Piece';
      uomSymbol = found.Symbol || (found.Name ? found.Name.toLowerCase() : 'pcs');
    }
  }

  if (priceUomLabel) {
    priceUomLabel.textContent = `${uomName} (${uomSymbol})`;
  }

  if (effectiveUnitPriceDisplay) {
    const rawPrice = inputPrice && inputPrice.value.trim() !== '' ? parseFloat(inputPrice.value) : null;
    const rawLotSize = inputLotSize && inputLotSize.value.trim() !== '' ? parseFloat(inputLotSize.value) : 1;
    const lotSize = !isNaN(rawLotSize) && rawLotSize > 0 ? rawLotSize : 1;

    if (rawPrice !== null && !isNaN(rawPrice)) {
      const unitPrice = rawPrice / lotSize;
      const formatted = unitPrice.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 5 });
      effectiveUnitPriceDisplay.textContent = `$${formatted} / ${uomSymbol}`;
    } else {
      effectiveUnitPriceDisplay.textContent = '-';
    }
  }
}

export function populateManufacturersDropdown() {
  const select = document.getElementById('input-manufacturer');
  if (!select) return;
  select.innerHTML = '<option value="">None</option>';
  manufacturers.forEach(m => {
    const opt = document.createElement('option');
    opt.value = m.id;
    opt.textContent = m.name;
    select.appendChild(opt);
  });
}

export function renderDatasheetsList() {
  const container = document.getElementById('datasheets-list');
  if (!container) return;
  container.innerHTML = '';
  
  if (currentDatasheets.length === 0) {
    container.innerHTML = '<div class="tab-description" style="margin: 0; font-style: italic;">No datasheet PDFs available.</div>';
    return;
  }
  
  currentDatasheets.forEach((file, index) => {
    const btn = document.createElement('a');
    btn.href = file.url;
    btn.target = '_blank';
    btn.className = 'datasheet-btn';
    btn.title = `Open ${file.visible_name || file.name}`;
    
    const icon = document.createElement('i');
    icon.className = 'fa-solid fa-file-pdf pdf-icon';
    
    const deleteBtn = document.createElement('button');
    deleteBtn.className = 'btn-delete-datasheet';
    deleteBtn.innerHTML = '<i class="fa-solid fa-trash-can"></i>';
    deleteBtn.title = 'Remove datasheet';
    deleteBtn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      showConfirmModal(
        'Remove Datasheet',
        'Are you sure you want to remove this datasheet?',
        '<i class="fa-solid fa-file-pdf pdf-icon"></i>',
        () => {
          currentDatasheets.splice(index, 1);
          renderDatasheetsList();
          checkChanges();
          showToast('Datasheet removed.');
        }
      );
    });
    
    btn.appendChild(deleteBtn);
    btn.appendChild(icon);
    container.appendChild(btn);
  });
}

export function renderGallery() {
  if (!galleryContainer) return;
  galleryContainer.innerHTML = '';
  
  if (currentImages.length === 0) {
    galleryContainer.innerHTML = `
      <div class="gallery-placeholder">
        <span>📷</span>
        <span>No images available for this item</span>
      </div>
    `;
  } else {
    currentImages.forEach((img, index) => {
      const imgCard = document.createElement('div');
      imgCard.className = 'gallery-image-card';
      imgCard.style.cursor = 'pointer';
      imgCard.innerHTML = `<img src="${escapeHtml(img.url)}" alt="Item image" />`;
      
      imgCard.addEventListener('click', () => {
        openGalleryOverlay(index);
      });
      
      const deleteBtn = document.createElement('button');
      deleteBtn.className = 'btn-delete-image';
      deleteBtn.innerHTML = '<i class="fa-solid fa-trash-can"></i>';
      deleteBtn.title = 'Remove photo';
      deleteBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        showConfirmModal(
          'Remove Photo',
          'Are you sure you want to remove this photo?',
          `<img src="${escapeHtml(img.url)}" alt="Preview" />`,
          () => {
            currentImages.splice(index, 1);
            renderGallery();
            checkChanges();
            showToast('Photo removed.');
          }
        );
      });
      imgCard.appendChild(deleteBtn);
      galleryContainer.appendChild(imgCard);
    });
  }

  // Append the Add Photo card
  const addCard = document.createElement('div');
  addCard.className = 'gallery-image-card add-image-card';
  addCard.id = 'btn-add-photo';
  addCard.innerHTML = `
    <i class="fa-solid fa-plus add-icon"></i>
    <span>Add Photo</span>
  `;
  addCard.addEventListener('click', () => {
    const input = document.getElementById('input-photo-file');
    if (input) input.click();
  });
  galleryContainer.appendChild(addCard);
}

export function openGalleryOverlay(index) {
  if (currentImages.length === 0) return;
  setCurrentGalleryIndex(index);
  const overlay = document.getElementById('gallery-overlay');
  const img = document.getElementById('gallery-overlay-img');
  if (!overlay || !img) return;
  
  img.src = currentImages[currentGalleryIndex].url;
  overlay.style.display = 'flex';
  overlay.offsetHeight;
  overlay.classList.add('open');
}

export function closeGalleryOverlay() {
  const overlay = document.getElementById('gallery-overlay');
  if (!overlay) return;
  overlay.classList.remove('open');
  setTimeout(() => { overlay.style.display = 'none'; }, 300);
}

export function navigateGallery(direction) {
  if (currentImages.length === 0) return;
  setCurrentGalleryIndex((currentGalleryIndex + direction + currentImages.length) % currentImages.length);
  const img = document.getElementById('gallery-overlay-img');
  if (img) {
    img.src = currentImages[currentGalleryIndex].url;
  }
}

export async function handleDroppedFiles(files) {
  const validFiles = [];
  const invalidFiles = [];

  files.forEach(file => {
    const isPDF = file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf');
    const isImage = file.type.startsWith('image/') || /\.(png|jpe?g|gif|webp|svg)$/i.test(file.name);

    if (isPDF || isImage) {
      validFiles.push({ file, type: isPDF ? 'pdf' : 'image' });
    } else {
      invalidFiles.push(file.name);
    }
  });

  if (invalidFiles.length > 0) {
    showToast(`Discarded unsupported files: ${invalidFiles.join(', ')}`, 'error');
  }

  if (validFiles.length === 0) return;

  const total = validFiles.length;
  let successCount = 0;
  let failCount = 0;

  for (let i = 0; i < total; i++) {
    const { file, type } = validFiles[i];
    showToast(`Uploading file ${i + 1} of ${total}: ${file.name}...`);

    try {
      const uploadedFile = await uploadDatasheet(file);
      if (type === 'pdf') {
        currentDatasheets.push(uploadedFile);
      } else {
        currentImages.push(uploadedFile);
      }
      successCount++;
    } catch (err) {
      console.error(`Failed to upload ${file.name}:`, err);
      failCount++;
    }
  }

  renderDatasheetsList();
  renderGallery();
  checkChanges();

  if (successCount > 0 && failCount === 0) {
    showToast(`Successfully uploaded ${successCount} file(s).`);
  } else if (successCount > 0 && failCount > 0) {
    showToast(`Uploaded ${successCount} file(s), but ${failCount} failed.`, 'error');
  } else if (failCount > 0) {
    showToast(`Failed to upload ${failCount} file(s).`, 'error');
  }
}

export function renderItemRelations(item) {
  const containedContainer = document.getElementById('contained-items-list');
  const containingContainer = document.getElementById('containing-items-list');
  
  if (containedContainer) {
    containedContainer.innerHTML = '';
    const containedList = item.contained_items || [];
    if (containedList.length === 0) {
      containedContainer.innerHTML = '<div style="color: var(--text-secondary); font-style: italic; text-align: center; padding: 1rem 0;">No contained items</div>';
    } else {
      containedList.forEach(rel => {
        containedContainer.appendChild(createRelationRowElement(rel));
      });
    }
  }
  
  if (containingContainer) {
    containingContainer.innerHTML = '';
    const containingList = item.containing_items || [];
    if (containingList.length === 0) {
      containingContainer.innerHTML = '<div style="color: var(--text-secondary); font-style: italic; text-align: center; padding: 1rem 0;">No parent assemblies contain this item</div>';
    } else {
      containingList.forEach(rel => {
        containingContainer.appendChild(createRelationRowElement(rel));
      });
    }
  }
}

export function createRelationRowElement(rel) {
  const rowEl = document.createElement('div');
  rowEl.className = 'tree-row';
  rowEl.style.position = 'relative';
  rowEl.style.overflow = 'hidden';
  rowEl.style.display = 'block';
  
  const menuEl = document.createElement('div');
  menuEl.className = 'row-action-menu';
  
  const goBtn = document.createElement('button');
  goBtn.className = 'row-menu-btn enabled';
  goBtn.innerHTML = '<i class="fa-solid fa-up-right-from-square"></i>';
  goBtn.title = 'Go to Item';
  goBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    navigateToItem(rel.id);
  });
  
  const deleteBtn = document.createElement('button');
  deleteBtn.className = 'row-menu-btn enabled';
  deleteBtn.innerHTML = '<i class="fa-solid fa-trash"></i>';
  deleteBtn.title = 'Sever Assembly Relation';
  deleteBtn.style.color = 'var(--color-danger)';
  deleteBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    handleSeverRelation(rel.edge_id);
  });
  
  const editBtn = document.createElement('button');
  editBtn.className = 'row-menu-btn enabled';
  editBtn.innerHTML = '<i class="fa-solid fa-pen-to-square"></i>';
  editBtn.title = 'Edit Assembly Properties';
  editBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    openAssemblyModal({
      edgeId: rel.edge_id,
      parentId: rel.parent_id,
      childId: rel.child_id,
      quantity: rel.quantity,
      length: rel.length,
      pcb_symbol: rel.pcb_symbol,
      uom_id: rel.uom_id,
      uom: rel.uom
    });
  });
  
  menuEl.appendChild(goBtn);
  menuEl.appendChild(editBtn);
  menuEl.appendChild(deleteBtn);
  rowEl.appendChild(menuEl);
  
  const contentWrapper = document.createElement('div');
  contentWrapper.className = 'row-content-wrapper';
  contentWrapper.style.gridTemplateColumns = '2fr 1.5fr 1fr';
  contentWrapper.style.padding = '0.75rem 1rem';
  
  const descCol = document.createElement('div');
  descCol.className = 'col-desc';
  descCol.style.fontWeight = '500';
  descCol.textContent = rel.description || 'Unknown description';
  
  const pnCol = document.createElement('div');
  pnCol.className = 'col-pn';
  
  const pnSpan = document.createElement('span');
  pnSpan.className = 'pn-number';
  pnSpan.textContent = rel.part_number;
  pnCol.appendChild(pnSpan);
  
  if (rel.revision) {
    const revTag = document.createElement('span');
    revTag.className = 'revision-tag active';
    revTag.style.fontSize = '0.65rem';
    revTag.style.padding = '0.05rem 0.25rem';
    revTag.style.marginLeft = '0.5rem';
    revTag.textContent = rel.revision;
    const relState = rel.state || (rel.id ? getItemState(allItems.find(i => i.id === rel.id)) : 'Unknown');
    applyRevisionTagStateColor(revTag, relState, true);
    if (relState) {
      revTag.title = `State: ${relState}`;
    }
    pnCol.appendChild(revTag);
  }
  
  const qtyCol = document.createElement('div');
  qtyCol.className = 'col-qty';
  qtyCol.style.textAlign = 'right';
  qtyCol.style.color = 'var(--color-gold)';
  qtyCol.style.fontSize = '0.85rem';
  qtyCol.textContent = rel.amount_label || '';
  
  contentWrapper.appendChild(descCol);
  contentWrapper.appendChild(pnCol);
  contentWrapper.appendChild(qtyCol);
  rowEl.appendChild(contentWrapper);
  
  rowEl.addEventListener('click', (e) => {
    if (e.target.closest('.row-menu-btn')) return;
    
    const isCurrentlyOpen = rowEl.classList.contains('menu-open');
    
    const container = rowEl.closest('.relations-list-container');
    if (container) {
      container.querySelectorAll('.tree-row.menu-open').forEach(r => {
        if (r !== rowEl) r.classList.remove('menu-open');
      });
    }
    
    if (isCurrentlyOpen) {
      rowEl.classList.remove('menu-open');
    } else {
      rowEl.classList.add('menu-open');
    }
  });
  
  rowEl.addEventListener('dblclick', (e) => {
    if (e.target.closest('.row-menu-btn')) return;
    navigateToItem(rel.id);
  });
  
  return rowEl;
}

export async function handleSeverRelation(edgeId) {
  if (!confirm("Are you sure you want to sever this assembly relation?")) {
    return;
  }
  
  try {
    showToast('Severing relation...');
    await deleteAssembly(edgeId);
    showToast('Assembly relation severed.');
    if (currentItemId) {
      await showItemPage(currentItemId);
    }
  } catch (err) {
    showToast(`Failed to sever relation: ${err.message}`, 'error');
  }
}

export function renderRevisionTags(currentItem) {
  if (!revisionTagsContainer) return;
  revisionTagsContainer.innerHTML = '';

  const partNumber = currentItem["Part Number"] || currentItem.part_number;
  if (!partNumber) return;

  const revisions = allItems
    .filter(item => (item["Part Number"] || item.part_number) === partNumber)
    .map(item => ({
      id: item.id,
      revision: item["Revision"] || item.revision || '',
      state: getItemState(item)
    }));

  revisions.sort((a, b) => {
    const revA = a.revision;
    const revB = b.revision;
    if (revA.length !== revB.length) {
      return revA.length - revB.length;
    }
    return revA.localeCompare(revB);
  });

  revisions.forEach(revItem => {
    const tag = document.createElement('a');
    tag.className = 'revision-tag';
    tag.textContent = revItem.revision || 'N/A';
    
    const isActive = revItem.id === currentItemId;
    if (isActive) {
      tag.classList.add('active');
    } else {
      tag.addEventListener('click', (e) => {
        e.preventDefault();
        navigateToItem(revItem.id);
      });
    }
    applyRevisionTagStateColor(tag, revItem.state, isActive);
    if (revItem.state) {
      tag.title = `State: ${revItem.state}`;
    }
    revisionTagsContainer.appendChild(tag);
  });

  const addTag = document.createElement('a');
  addTag.className = 'revision-tag';
  addTag.textContent = '+ Add';
  addTag.title = 'Add New Revision';
  addTag.style.cursor = 'pointer';
  addTag.addEventListener('click', (e) => {
    e.preventDefault();
    if (isBusy) return;
    openAddRevisionModal(currentItem);
  });
  revisionTagsContainer.appendChild(addTag);
}

// New Revision: the QI-001 revision assessment dialog lives in revision-dialog.js.
export function openAddRevisionModal(item) {
  return openRevisionDialog(item, {
    isBusy: () => isBusy,
    setBusy: (busy) => {
      setIsBusy(busy);
      document.body.classList.toggle('ui-busy', busy);
    },
    onError: (message) => showToast(`Failed to open the revision assessment: ${message}`, 'error'),
    onCreated: (newItem) => {
      showToast(`Revision ${newItem.Revision || ''} created!`);
      setIsFlatItemsLoaded(false);
      navigateToItem(newItem.id);
    }
  });
}
