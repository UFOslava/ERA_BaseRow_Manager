import {
  createAssembly, createInstructionStep, deleteAssembly, deleteInstructionSet, deleteInstructionStep, fetchInstructionSetDetails,
  fetchInstructionSets, fetchItem, fetchQuickActionTemplates, reorderInstructionSteps, updateAssembly, updateInstructionStep,
  updateItem, uploadDatasheet
} from '../api.js';
import { escapeHtml } from '../escape.js';
import { getFullPn, openAssemblyModal } from './assembly-modal.js';
import { ensureAllItemsLoaded } from './data.js';
import {
  assemblyInstructionsView, bomExplorerView, btnAddInstructionSet, btnAddStep, btnBackFromInstructions, btnCancelInstructionStep,
  btnCloseInstructionStepModal, btnDeleteInstructionSet, btnSaveInstructionStep, btnUploadStepPhoto, instructionsComparisonList, instructionSetsList,
  instructionsParentDesc, instructionsParentPn, instructionsSetTitleBadge, instructionStepModal, instructionStepModalTitle, instructionStepsContainer,
  itemDetailsView, stepInputAction, stepInputDescription, stepInputPhotoFile, stepInputQty, stepInputTool,
  stepPhotoPreview, stepTextPreview
} from './dom.js';
import { showItemPage, updateHeaderScrollState } from './item-page.js';
import { initItemPicker, openItemPicker } from './item-picker.js';
import { showExplorerPage } from './router.js';
import {
  allItems, currentActionItems, currentInstructionComparison, currentInstructionParentId, currentInstructionSetIndex, currentInstructionSteps,
  currentItemId, currentToolSlots, editingStepId, insertStepAtIndex, setCurrentActionItems, setCurrentInstructionComparison,
  setCurrentInstructionParentId, setCurrentInstructionSetIndex, setCurrentInstructionSteps, setCurrentParentItemDetails, setCurrentToolSlots, setEditingStepId,
  setInsertStepAtIndex, setStepPhotoUpload, stepPhotoUpload
} from './state.js';
import { setButtonLoading, showConfirmModal, showToast, withBusy } from './ui.js';
import { openWiExportModal } from './wi-export.js';
// Work instruction editor: instruction sets, steps, action items, tools and the step modal.

export function insertTextAtCursor(textarea, text) {
  if (!textarea) return;
  const start = textarea.selectionStart;
  const end = textarea.selectionEnd;
  const val = textarea.value;
  textarea.value = val.substring(0, start) + text + val.substring(end);
  textarea.selectionStart = textarea.selectionEnd = start + text.length;
  textarea.focus();
  textarea.dispatchEvent(new Event('input'));
}

export function evaluateInstructionText(template, options = {}) {
  let str = template;

  let partSlots = options.partSlots;
  let toolSlots = options.toolSlots;
  const action = options.action;

  // Fallback to legacy single arguments if slots are not provided
  if (!partSlots) {
    if (options.childNames && options.childNames.length > 0) {
      partSlots = options.childNames.map(name => {
        return { id: 1, quantity: 1, toll: true, part_number: '', description: name };
      });
    } else if (options.childName) {
      const qtyVal = parseInt(options.qty, 10) || 1;
      partSlots = [{ id: 1, quantity: qtyVal, toll: true, part_number: '', description: options.childName }];
    } else {
      partSlots = [];
    }
  }

  if (!toolSlots) {
    if (options.toolName) {
      toolSlots = [{ id: 1, quantity: 1, part_number: '', description: options.toolName }];
    } else {
      toolSlots = [];
    }
  }

  const formatSlot = (slot) => {
    if (!slot || slot.id === null || slot.id === undefined) return null;
    const qty = slot.quantity || 1;
    const prefix = (qty > 1) ? `${qty}x ` : '';
    const desc = slot.description || 'No description';
    let pn = slot.full_pn || slot.part_number || slot.pn || '';
    const rev = slot.revision || slot.rev || '';
    const lenVal = parseFloat(slot.length);
    const uomStr = slot.uom_symbol || slot.uom || (lenVal > 0 ? 'mm' : '');
    const lenStr = (lenVal > 0) ? ` (${lenVal}${uomStr})` : '';
    if (pn) {
      if (rev && !pn.includes('Rev.')) {
        pn = `${pn} Rev.${rev}`;
      }
      return `${prefix}"${desc}" (${pn}${lenStr})`;
    }
    return `${prefix}${desc}${lenStr}`;
  };

  const filledParts = partSlots.map(formatSlot).filter(Boolean);
  const filledTools = toolSlots.map(formatSlot).filter(Boolean);

  const defaultPart = filledParts.length > 0 ? filledParts.join(', ') : '[Action Item A]';
  const defaultTool = filledTools.length > 0 ? filledTools.join(', ') : '[Tool]';

  if (!str) {
    let base = `${action || 'Assemble'} ${defaultPart}`;
    if (filledTools.length > 0) base += ` using ${defaultTool}`;
    return base;
  }

  for (let i = 0; i < 20; i++) {
    const token = `{a.${i + 1}}`;
    if (str.includes(token)) {
      const slot = partSlots[i];
      const val = slot ? (formatSlot(slot) || `[Empty Slot ${token}]`) : `[Slot ${token} not found]`;
      str = str.replaceAll(token, val);
    }
  }

  for (let i = 0; i < 20; i++) {
    const token = `{t.${i + 1}}`;
    if (str.includes(token)) {
      const slot = toolSlots[i];
      const val = slot ? (formatSlot(slot) || `[Empty Slot ${token}]`) : `[Slot ${token} not found]`;
      str = str.replaceAll(token, val);
    }
  }

  return str.replaceAll('{action}', action || 'Assemble');
}

export function updateStepTextPreview() {
  if (!stepTextPreview) return;
  const tpl = stepInputDescription ? stepInputDescription.value : '';
  const action = stepInputAction ? stepInputAction.value.trim() : '';

  const preview = evaluateInstructionText(tpl, { 
    partSlots: currentActionItems, 
    toolSlots: currentToolSlots, 
    action 
  });
  stepTextPreview.textContent = preview;
}

export async function loadInstructionSetsForItem(parentId) {
  if (!instructionSetsList) return;
  instructionSetsList.innerHTML = '<div style="color: var(--text-secondary); font-size: 0.85rem;">Loading instruction sets...</div>';
  try {
    const sets = await fetchInstructionSets(parentId);
    if (!sets || sets.length === 0) {
      instructionSetsList.innerHTML = `
        <div style="display: flex; align-items: center; justify-content: space-between; padding: 0.6rem; background: rgba(0,0,0,0.3); border: 1px dashed var(--card-border);">
          <span style="color: var(--text-secondary); font-size: 0.85rem;">No instruction sets created yet.</span>
        </div>`;
      return;
    }
    instructionSetsList.innerHTML = '';
    sets.forEach(s => {
      const setRow = document.createElement('div');
      setRow.style.cssText = 'display: flex; align-items: center; justify-content: space-between; padding: 0.6rem 0.8rem; background: rgba(0,0,0,0.4); border: 1px solid var(--card-border); border-radius: 4px;';
      
      const isBalanced = s.is_balanced === true;
      const scaleIconHtml = isBalanced
        ? `<i class="fa-solid fa-scale-balanced scale-status-icon" style="color: #4ade80; font-size: 1.1rem; margin-right: 0.6rem;" title="Balanced: all component quantities match the assembly hierarchy"></i>`
        : `<i class="fa-solid fa-scale-unbalanced scale-status-icon" style="color: #f87171; font-size: 1.1rem; margin-right: 0.6rem;" title="Unbalanced: discrepancies exist between instructed items and assembly hierarchy"></i>`;

      setRow.innerHTML = `
        <div style="display: flex; align-items: center;">
          ${scaleIconHtml}
          <div>
            <span style="font-weight: 600; color: var(--color-gold-bright);">Instruction Set #${s.set_index}</span>
            <span style="margin-left: 0.5rem; font-size: 0.8rem; color: var(--text-secondary);">(${s.step_count} step${s.step_count === 1 ? '' : 's'})</span>
          </div>
        </div>
        <div style="display: flex; gap: 0.5rem;">
          <button class="btn btn-secondary btn-sm btn-open-set" data-set-index="${s.set_index}"><i class="fa-solid fa-pen-to-square"></i> Open Editor</button>
          <button class="btn btn-primary btn-sm btn-export-set" data-set-index="${s.set_index}"><i class="fa-solid fa-file-word"></i> Export WI</button>
        </div>
      `;
      setRow.querySelector('.btn-open-set').addEventListener('click', () => {
        openAssemblyInstructionsView(parentId, s.set_index);
      });
      setRow.querySelector('.btn-export-set').addEventListener('click', () => {
        openWiExportModal(parentId, s.set_index);
      });
      instructionSetsList.appendChild(setRow);
    });
  } catch (err) {
    instructionSetsList.innerHTML = `<div style="color: var(--color-danger); font-size: 0.85rem;">Failed to load sets: ${escapeHtml(err.message)}</div>`;
  }
}

export async function openAssemblyInstructionsView(parentId, setIndex) {
  setCurrentInstructionParentId(parentId);
  setCurrentInstructionSetIndex(setIndex);

  if (bomExplorerView) bomExplorerView.style.display = 'none';
  if (itemDetailsView) itemDetailsView.style.display = 'none';
  if (assemblyInstructionsView) assemblyInstructionsView.style.display = 'block';
  updateHeaderScrollState();

  if (instructionsSetTitleBadge) instructionsSetTitleBadge.textContent = `Set ${setIndex}`;

  try {
    setCurrentParentItemDetails(await fetchItem(parentId));
  } catch (err) {
    console.error("Failed to preload parent item details", err);
  }

  await ensureAllItemsLoaded();
  const parentItem = allItems.find(i => i.id === parentId);
  if (parentItem) {
    if (instructionsParentPn) instructionsParentPn.textContent = getFullPn(parentItem);
    if (instructionsParentDesc) instructionsParentDesc.textContent = parentItem["Item description"] || '';
  }

  await renderInstructionSetDetailsView();
}

export async function renderInstructionSetDetailsView() {
  if (!currentInstructionParentId) return;

  if (instructionsComparisonList) instructionsComparisonList.innerHTML = '<div style="padding: 1rem; color: var(--text-secondary);">Calculating items count comparison...</div>';
  if (instructionStepsContainer) instructionStepsContainer.innerHTML = '<div style="padding: 1rem; color: var(--text-secondary);">Loading steps...</div>';

  try {
    const details = await fetchInstructionSetDetails(currentInstructionParentId, currentInstructionSetIndex);
    setCurrentInstructionSteps(details.steps || []);
    setCurrentInstructionComparison(details.comparison || []);

    if (instructionsComparisonList) {
      if (currentInstructionComparison.length === 0) {
        instructionsComparisonList.innerHTML = '<div style="padding: 1rem; color: var(--text-secondary);">No hierarchy or instructed items for this set.</div>';
      } else {
        instructionsComparisonList.innerHTML = '';

        const allSubAssemblies = details.sub_assemblies || [];

        // Separate direct items from derived sub-assembly items
        const directItems = [];
        const derivedGroups = {}; // parent_id -> { parent_id, parent_pn, parent_description, parent_blackbox, items: [] }

        currentInstructionComparison.forEach(c => {
          // If this item has origins in sub-assemblies, add entries to the sub-assembly groups
          if (c.origins && c.origins.length > 0) {
            c.origins.forEach(o => {
              if (o.is_derived && o.parent_id && o.parent_id !== currentInstructionParentId) {
                if (!derivedGroups[o.parent_id]) {
                  derivedGroups[o.parent_id] = {
                    parent_id: o.parent_id,
                    parent_pn: o.parent_pn || `Sub-assembly #${o.parent_id}`,
                    parent_description: o.parent_description || '',
                    parent_blackbox: o.parent_blackbox || false,
                    items: []
                  };
                }
                derivedGroups[o.parent_id].items.push({
                  ...c,
                  parent_id: o.parent_id,
                  parent_pn: o.parent_pn,
                  parent_description: o.parent_description,
                  parent_blackbox: o.parent_blackbox,
                  edge_id: o.edge_id,
                  unit_qty: o.unit_qty,
                  required_qty: o.total_qty || o.unit_qty,
                  length: o.length,
                  pcb_symbol: o.pcb_symbol,
                  is_derived: true
                });
              }
            });
          } else if (c.is_derived && c.parent_id && c.parent_id !== currentInstructionParentId) {
            if (!derivedGroups[c.parent_id]) {
              derivedGroups[c.parent_id] = {
                parent_id: c.parent_id,
                parent_pn: c.parent_pn || `Sub-assembly #${c.parent_id}`,
                parent_description: c.parent_description || '',
                parent_blackbox: c.parent_blackbox || false,
                items: []
              };
            }
            derivedGroups[c.parent_id].items.push(c);
          }

          // If this item is not in hierarchy, OR has direct requirements under the main parent:
          const hasDirectOrigin = c.origins && c.origins.length > 0
            ? c.origins.some(o => !o.is_derived)
            : !c.is_derived;

          if (!c.in_hierarchy || hasDirectOrigin) {
            directItems.push(c);
          }
        });

        // Helper to render a single comparison row
        const createComparisonRow = (c, isDerived = false) => {
          const row = document.createElement('div');
          row.className = 'comparison-row';
          row.style.cssText = 'display: flex; flex-direction: column; gap: 0.25rem; padding: 0.6rem 1.2rem; border-bottom: 1px solid var(--card-border); font-weight: normal; font-size: 0.9rem; overflow: hidden;';
          
          let badgeClass = 'badge-discrepancy-ok';
          if (c.discrepancy === 'Missing Instruction') badgeClass = 'badge-discrepancy-missing';
          else if (c.discrepancy === 'Under-instructed') badgeClass = 'badge-discrepancy-under';
          else if (c.discrepancy === 'Over-instructed') badgeClass = 'badge-discrepancy-over';
          else if (c.discrepancy === 'Not in Hierarchy') badgeClass = 'badge-discrepancy-notin';

          let quickAction = '';
          if (c.discrepancy === 'Not in Hierarchy') {
            let optionsHtml = `<option value="${currentInstructionParentId}">Direct (Main Assembly)</option>`;
            if (allSubAssemblies && allSubAssemblies.length > 0) {
              allSubAssemblies.forEach(sa => {
                optionsHtml += `<option value="${escapeHtml(sa.id)}">${escapeHtml(sa.part_number)}</option>`;
              });
            }
            quickAction = `
              <div style="display: flex; gap: 0.35rem; align-items: center; justify-content: flex-end;">
                <select class="form-input target-parent-select" style="max-width: 140px; padding: 0.2rem 0.4rem; font-size: 0.75rem; height: auto;">
                  ${optionsHtml}
                </select>
                <button class="btn btn-secondary btn-sm btn-quick-link" data-child-id="${c.item_id}" data-qty="${c.instructed_qty}" title="Add to chosen hierarchy"><i class="fa-solid fa-plus"></i> Add</button>
              </div>
            `;
          } else if (isDerived) {
            if (c.discrepancy !== 'OK') {
              quickAction = `<button class="btn btn-secondary btn-sm btn-edit-derived-relation" data-edge-id="${c.edge_id}" title="Edit properties in sub-assembly"><i class="fa-solid fa-pen-to-square"></i> Edit in Sub-assembly</button>`;
            } else {
              quickAction = `<div style="display: flex; align-items: center; justify-content: flex-end; gap: 0.5rem;"><span style="color: #4ade80; font-size: 0.8rem;"><i class="fa-solid fa-check"></i> Balanced</span> <button class="btn btn-secondary btn-sm btn-edit-derived-relation" data-edge-id="${c.edge_id}" style="padding: 0.15rem 0.4rem; font-size: 0.75rem;" title="Edit properties in sub-assembly"><i class="fa-solid fa-pen"></i></button></div>`;
            }
          } else {
            if (c.discrepancy !== 'OK') {
              const derivedQty = Number(c.derived_required_qty || 0);
              const targetDirectQty = Math.max(0, Number(c.instructed_qty) - derivedQty);
              if (targetDirectQty === 0) {
                quickAction = `<button class="btn btn-secondary btn-sm btn-quick-update" data-edge-id="${c.edge_id}" data-length="${c.required_length}" data-qty="0"><i class="fa-solid fa-trash-can"></i> Remove Dependency</button>`;
              } else {
                quickAction = `<button class="btn btn-secondary btn-sm btn-quick-update" data-edge-id="${c.edge_id}" data-length="${c.required_length}" data-qty="${targetDirectQty}"><i class="fa-solid fa-pen"></i> Set Hierarchy Qty to ${targetDirectQty}</button>`;
              }
            } else {
              quickAction = `<span style="color: #4ade80; font-size: 0.8rem;"><i class="fa-solid fa-check"></i> Balanced</span>`;
            }
          }

          row.innerHTML = `
            <div class="comparison-main-row" style="display: grid; grid-template-columns: 2fr 1fr 1fr 1.5fr 1.5fr; align-items: center; width: 100%;">
              <div style="min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;"><strong style="color: var(--color-gold-bright);">${escapeHtml(c.part_number)}</strong></div>
              <div>${escapeHtml(c.amount_label)}</div>
              <div>${escapeHtml(c.amount_label_instructed)}</div>
              <div><span class="badge ${badgeClass}">${escapeHtml(c.discrepancy)}</span></div>
              <div style="text-align: right;">${quickAction}</div>
            </div>
            ${c.description ? `<div class="comparison-desc-row" style="font-size: 0.8rem; color: var(--text-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; width: 100%;" title="${escapeHtml(c.description)}">${escapeHtml(c.description)}</div>` : ''}
          `;

          const btnLink = row.querySelector('.btn-quick-link');
          if (btnLink) {
            btnLink.addEventListener('click', async () => {
              const selectEl = row.querySelector('.target-parent-select');
              const targetParentId = selectEl ? parseInt(selectEl.value) : currentInstructionParentId;
              await withBusy(btnLink, async () => {
                try {
                  showToast('Adding item to hierarchy...');
                  await createAssembly(targetParentId, c.item_id, c.instructed_qty, 0, 'N/A');
                  showToast('Added to hierarchy!');
                  await renderInstructionSetDetailsView();
                } catch (e) {
                  showToast(e.message, 'error');
                }
              }, '<i class="fa-solid fa-spinner fa-spin"></i>');
            });
          }

          const btnEditDerived = row.querySelector('.btn-edit-derived-relation');
          if (btnEditDerived) {
            btnEditDerived.addEventListener('click', () => {
              openAssemblyModal({
                edgeId: c.edge_id,
                parentId: c.parent_id,
                childId: c.item_id,
                quantity: c.unit_qty,
                length: c.length,
                pcb_symbol: c.pcb_symbol
              });
            });
          }

          const btnUpdate = row.querySelector('.btn-quick-update');
          if (btnUpdate) {
            btnUpdate.addEventListener('click', async () => {
              await withBusy(btnUpdate, async () => {
                try {
                  const bomItem = await fetchItem(currentInstructionParentId);
                  const rel = c.edge_id ? (bomItem.contained_items || []).find(r => r.edge_id === c.edge_id) : null;
                  const derivedQty = Number(c.derived_required_qty || 0);
                  const targetDirectQty = Math.max(0, Number(c.instructed_qty) - derivedQty);

                  if (rel) {
                    if (targetDirectQty === 0) {
                      showToast('Removing dependency from hierarchy...');
                      await deleteAssembly(rel.edge_id);
                      showToast('Dependency removed!');
                    } else {
                      showToast('Updating hierarchy quantity...');
                      await updateAssembly(rel.edge_id, targetDirectQty, rel.length, rel.pcb_symbol, currentInstructionParentId, c.item_id);
                      showToast('Hierarchy quantity updated!');
                    }
                  } else {
                    if (targetDirectQty > 0) {
                      await createAssembly(currentInstructionParentId, c.item_id, targetDirectQty, 0, 'N/A');
                      showToast('Hierarchy quantity updated!');
                    }
                  }
                  await renderInstructionSetDetailsView();
                } catch (e) {
                  showToast(e.message, 'error');
                }
              }, '<i class="fa-solid fa-spinner fa-spin"></i>');
            });
          }

          return row;
        };

        // Render direct items
        if (directItems.length > 0) {
          if (Object.keys(derivedGroups).length > 0) {
            const directHeader = document.createElement('div');
            directHeader.className = 'direct-items-header';
            directHeader.style.cssText = 'padding: 0.4rem 0.8rem; background: rgba(255,255,255,0.02); border-bottom: 1px solid var(--card-border); font-size: 0.8rem; font-weight: 600; color: var(--color-gold); display: flex; align-items: center; gap: 0.5rem;';
            directHeader.innerHTML = `<i class="fa-solid fa-folder-tree"></i> Direct Items (${directItems.length})`;
            instructionsComparisonList.appendChild(directHeader);
          }
          directItems.forEach(c => {
            instructionsComparisonList.appendChild(createComparisonRow(c, false));
          });
        }

        // Render derived sub-assembly groups
        for (const [pId, group] of Object.entries(derivedGroups)) {
          const groupContainer = document.createElement('div');
          groupContainer.className = 'subassembly-comparison-group';
          groupContainer.style.cssText = 'margin-top: 0.75rem; border-top: 2px solid var(--card-border); background: rgba(0,0,0,0.15);';

          const groupHeader = document.createElement('div');
          groupHeader.className = 'subassembly-group-header';
          groupHeader.style.cssText = 'display: flex; justify-content: space-between; align-items: center; padding: 0.5rem 0.8rem; background: rgba(255,255,255,0.03); border-bottom: 1px solid var(--card-border);';
          
          groupHeader.innerHTML = `
            <div style="display: flex; align-items: center; gap: 0.5rem; min-width: 0;">
              <i class="fa-solid fa-layer-group" style="color: var(--color-gold-bright);"></i>
              <span style="font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-secondary);">Sub-assembly:</span>
              <strong style="color: var(--color-gold-bright);">${escapeHtml(group.parent_pn)}</strong>
              <span style="font-size: 0.8rem; color: var(--text-secondary); text-overflow: ellipsis; overflow: hidden; white-space: nowrap;">${escapeHtml(group.parent_description || '')}</span>
              <span class="badge" style="font-size: 0.75rem; background: rgba(197, 160, 89, 0.15); color: var(--color-gold);">${group.items.length} derived item${group.items.length === 1 ? '' : 's'}</span>
            </div>
            <div style="display: flex; align-items: center; gap: 0.5rem;">
              <button class="btn btn-secondary btn-sm btn-toggle-blackbox" data-parent-id="${group.parent_id}" title="Toggle Blackbox flag on this sub-assembly">
                <i class="fa-solid fa-cube"></i> Set Blackbox
              </button>
            </div>
          `;

          const btnBlackbox = groupHeader.querySelector('.btn-toggle-blackbox');
          if (btnBlackbox) {
            btnBlackbox.addEventListener('click', () => {
              const newBlackboxState = !group.parent_blackbox;
              const actionText = newBlackboxState ? "enable Blackbox" : "disable Blackbox";
              showConfirmModal(
                "Toggle Blackbox Flag",
                `Are you sure you want to ${actionText} on "${group.parent_pn}"? This will ${newBlackboxState ? 'collapse its sub-components into a single requirement' : 'expand its sub-components'} in this comparison.`,
                `<div style="font-size: 0.9rem; color: var(--text-secondary);"><strong>${escapeHtml(group.parent_pn)}</strong><br>${escapeHtml(group.parent_description || '')}</div>`,
                async () => {
                  try {
                    showToast(`Updating Blackbox flag for ${group.parent_pn}...`);
                    await updateItem(group.parent_id, { "Blackbox": newBlackboxState });
                    showToast(`Blackbox flag ${newBlackboxState ? 'enabled' : 'disabled'}!`);
                    await renderInstructionSetDetailsView();
                  } catch (err) {
                    showToast(`Failed to update Blackbox: ${err.message}`, 'error');
                  }
                }
              );
            });
          }

          groupContainer.appendChild(groupHeader);

          group.items.forEach(c => {
            groupContainer.appendChild(createComparisonRow(c, true));
          });

          instructionsComparisonList.appendChild(groupContainer);
        }
      }
    }

    if (instructionStepsContainer) {
      if (currentInstructionSteps.length === 0) {
        instructionStepsContainer.innerHTML = '<div style="padding: 1.5rem; text-align: center; color: var(--text-secondary); border: 1px dashed var(--card-border);">No instruction steps in this set yet. Click "+ Add Step" to create the first step.</div>';
      } else {
        instructionStepsContainer.innerHTML = '';

        // Add the top-most divider (index 0)
        const topDivider = document.createElement('div');
        topDivider.className = 'add-step-divider-wrapper';
        topDivider.innerHTML = `
          <button class="btn btn-secondary btn-sm btn-insert-step" data-index="0">
            <i class="fa-solid fa-plus"></i> Insert Step Here
          </button>
        `;
        topDivider.querySelector('.btn-insert-step').addEventListener('click', () => {
          openInstructionStepModal(null, 0);
        });
        instructionStepsContainer.appendChild(topDivider);

        currentInstructionSteps.forEach((step, idx) => {
          const card = document.createElement('div');
          card.className = 'instruction-step-card';

          if (!step.part_slots) {
            const childItems = step.child_items && step.child_items.length > 0
              ? step.child_items
              : (step.child_item ? [step.child_item] : []);
            step.part_slots = childItems.map(c => ({
              id: c.id,
              part_number: c.part_number,
              description: c.description || '',
              toll: step.toll !== false,
              quantity: c.quantity || step.quantity || 1
            }));
          }
          if (!step.tool_slots) {
            step.tool_slots = step.tool ? [{
              id: step.tool.id,
              part_number: step.tool.part_number,
              description: step.tool.description || '',
              quantity: 1
            }] : [];
          }

          const filledPartSlots = (step.part_slots || []).filter(s => s.id !== null && s.id !== undefined);
          const childPn = filledPartSlots.map(c => {
            const qty = c.quantity || 1;
            const lenVal = parseFloat(c.length);
            const uomStr = c.uom_symbol || c.uom || (lenVal > 0 ? 'mm' : '');
            const lenStr = (lenVal > 0) ? ` (${lenVal}${uomStr})` : '';
            return qty > 1 ? `${qty}x ${c.part_number}${lenStr}` : `${c.part_number}${lenStr}`;
          }).join(', ') || 'None';

          const filledToolSlots = (step.tool_slots || []).filter(s => s.id !== null && s.id !== undefined);
          const toolPn = filledToolSlots.map(t => {
            const qty = t.quantity || 1;
            return qty > 1 ? `${qty}x ${t.part_number}` : t.part_number;
          }).join(', ') || '';

          const recPn = step.receiving_item ? step.receiving_item.part_number : 'Parent';

          const evalText = evaluateInstructionText(step.description, {
            partSlots: step.part_slots,
            toolSlots: step.tool_slots,
            action: step.action,
            qty: step.quantity,
            receivingName: step.receiving_item ? (step.receiving_item.description ? `"${step.receiving_item.description}" (${step.receiving_item.part_number})` : step.receiving_item.part_number) : ''
          });

          const allPrep = filledPartSlots.length > 0 && filledPartSlots.every(c => c.toll === false);
          const anyPrep = filledPartSlots.length > 0 && filledPartSlots.some(c => c.toll === false) && !allPrep;

          let tollBadgeHtml = '';
          if (allPrep) {
            tollBadgeHtml = '<span class="badge" style="background: rgba(239,68,68,0.15); border: 1px solid rgb(239,68,68); color: rgb(239,68,68);"><i class="fa-solid fa-ban"></i> Prep Only</span>';
          } else if (anyPrep) {
            tollBadgeHtml = '<span class="badge" style="background: rgba(234,179,8,0.15); border: 1px solid rgb(234,179,8); color: rgb(234,179,8);"><i class="fa-solid fa-triangle-exclamation"></i> Mixed Toll</span>';
          }

          let photoHtml = '';
          if (step.photo && step.photo.length > 0) {
            photoHtml = '<div style="margin-top: 0.5rem; display: flex; flex-wrap: wrap; gap: 0.5rem;">';
            step.photo.forEach(p => {
              photoHtml += `<img src="${escapeHtml(p.url)}" style="max-height: 120px; border-radius: 4px; border: 1px solid var(--card-border);" alt="Step Photo"/>`;
            });
            photoHtml += '</div>';
          }

          card.innerHTML = `
            <div class="step-card-header">
              <div style="display: flex; align-items: center; gap: 0.75rem;">
                <span class="step-drag-handle" title="Step ${idx + 1}"><i class="fa-solid fa-grip-vertical"></i></span>
                <span style="font-weight: 700; font-size: 1.1rem; color: var(--color-gold-bright);">Step ${idx + 1}</span>
                <div class="step-card-badges">
                  <span class="badge" style="background: rgba(197,160,89,0.15); border: 1px solid var(--color-gold); color: var(--color-gold);">${escapeHtml(step.action || 'Action')}</span>
                  <span class="badge" style="background: rgba(255,255,255,0.05); color: var(--text-primary);"><i class="fa-solid fa-cube"></i> ${escapeHtml(childPn)}</span>
                  ${step.receiving_item ? `<span class="badge" style="background: rgba(255,255,255,0.05); color: var(--text-secondary);"><i class="fa-solid fa-arrow-right"></i> onto ${escapeHtml(recPn)}</span>` : ''}
                  ${toolPn ? `<span class="badge" style="background: rgba(255,255,255,0.05); color: var(--text-secondary);"><i class="fa-solid fa-wrench"></i> ${escapeHtml(toolPn)}</span>` : ''}
                  ${tollBadgeHtml}
                </div>
              </div>
              <div style="display: flex; align-items: center; gap: 0.4rem;">
                <button class="btn btn-secondary btn-sm btn-move-up" title="Move Up" ${idx === 0 ? 'disabled' : ''}><i class="fa-solid fa-arrow-up"></i></button>
                <button class="btn btn-secondary btn-sm btn-move-down" title="Move Down" ${idx === currentInstructionSteps.length - 1 ? 'disabled' : ''}><i class="fa-solid fa-arrow-down"></i></button>
                <button class="btn btn-secondary btn-sm btn-edit-step" title="Edit Step"><i class="fa-solid fa-pen"></i> Edit</button>
                <button class="btn btn-secondary btn-sm btn-duplicate-step" title="Duplicate Step"><i class="fa-solid fa-copy"></i> Duplicate</button>
                <button class="btn btn-danger btn-sm btn-delete-step" title="Delete Step"><i class="fa-solid fa-trash"></i></button>
              </div>
            </div>
            <div style="font-size: 0.95rem; color: var(--text-primary); line-height: 1.5; background: rgba(0,0,0,0.3); padding: 0.75rem; border-radius: 4px; border-left: 3px solid var(--color-gold-bright); white-space: pre-wrap; word-break: break-word;">
              ${escapeHtml(evalText)}
            </div>
            ${photoHtml}
          `;

          card.querySelector('.btn-edit-step').addEventListener('click', () => openInstructionStepModal(step));

          const btnDuplicateStep = card.querySelector('.btn-duplicate-step');
          btnDuplicateStep?.addEventListener('click', async () => {
            await withBusy(btnDuplicateStep, async () => {
              try {
                showToast('Duplicating step...');
                const payload = {
                  action: step.action,
                  child_item_ids: filledPartSlots.map(c => c.id),
                  tool_ids: (step.tool_slots || []).map(t => t.id).filter(id => id !== null && id !== undefined),
                  receiving_item_id: step.receiving_item ? step.receiving_item.id : null,
                  description: step.description,
                  toll_map: step.toll_map,
                  tool_map: step.tool_map,
                  photo: step.photo || []
                };
                
                const newStep = await createInstructionStep(currentInstructionParentId, currentInstructionSetIndex, payload);
                const stepIds = currentInstructionSteps.map(s => s.id);
                stepIds.splice(idx + 1, 0, newStep.id);
                await reorderInstructionSteps(currentInstructionParentId, currentInstructionSetIndex, stepIds);
                await renderInstructionSetDetailsView();
                showToast('Step duplicated!');
              } catch (e) {
                showToast(e.message, 'error');
              }
            }, '<i class="fa-solid fa-spinner fa-spin"></i>');
          });

          const btnDeleteStep = card.querySelector('.btn-delete-step');
          btnDeleteStep.addEventListener('click', () => {
            showConfirmModal(
              'Delete Step',
              'Are you sure you want to delete this instruction step?',
              '',
              async () => {
                const restoreDelete = setButtonLoading(btnDeleteStep, '<i class="fa-solid fa-spinner fa-spin"></i>');
                try {
                  showToast('Deleting step...');
                  await deleteInstructionStep(step.id);
                  await renderInstructionSetDetailsView();
                } catch (e) {
                  showToast(e.message, 'error');
                  restoreDelete();
                }
              }
            );
          });

          const btnMoveUp = card.querySelector('.btn-move-up');
          btnMoveUp?.addEventListener('click', async () => {
            if (idx === 0) return;
            await withBusy(btnMoveUp, async () => {
              const newOrder = [...currentInstructionSteps];
              const temp = newOrder[idx];
              newOrder[idx] = newOrder[idx - 1];
              newOrder[idx - 1] = temp;
              showToast('Reordering steps...');
              await reorderInstructionSteps(currentInstructionParentId, currentInstructionSetIndex, newOrder.map(s => s.id));
              await renderInstructionSetDetailsView();
            }, '<i class="fa-solid fa-spinner fa-spin"></i>');
          });

          const btnMoveDown = card.querySelector('.btn-move-down');
          btnMoveDown?.addEventListener('click', async () => {
            if (idx === currentInstructionSteps.length - 1) return;
            await withBusy(btnMoveDown, async () => {
              const newOrder = [...currentInstructionSteps];
              const temp = newOrder[idx];
              newOrder[idx] = newOrder[idx + 1];
              newOrder[idx + 1] = temp;
              showToast('Reordering steps...');
              await reorderInstructionSteps(currentInstructionParentId, currentInstructionSetIndex, newOrder.map(s => s.id));
              await renderInstructionSetDetailsView();
            }, '<i class="fa-solid fa-spinner fa-spin"></i>');
          });

          instructionStepsContainer.appendChild(card);

          // Add a divider after this step (index idx + 1)
          const divider = document.createElement('div');
          divider.className = 'add-step-divider-wrapper';
          divider.innerHTML = `
            <button class="btn btn-secondary btn-sm btn-insert-step" data-index="${idx + 1}">
              <i class="fa-solid fa-plus"></i> Insert Step Here
            </button>
          `;
          divider.querySelector('.btn-insert-step').addEventListener('click', () => {
            openInstructionStepModal(null, idx + 1);
          });
          instructionStepsContainer.appendChild(divider);
        });
      }
    }
  } catch (err) {
    showToast(`Error rendering instructions: ${err.message}`, 'error');
  }
}

export function renderActionItemsList() {
  const container = document.getElementById('action-items-list-container');
  if (!container) return;
  container.innerHTML = '';
  
  if (currentActionItems.length === 0) {
    container.innerHTML = '<div style="color: var(--text-secondary); font-size: 0.85rem; text-align: center; padding: 0.5rem; width: 100%;">No action item slots. Click "+ Add Slot".</div>';
    return;
  }
  
  currentActionItems.forEach((slot, idx) => {
    const row = document.createElement('div');
    row.className = 'action-item-row';
    row.style.cssText = 'display: flex; flex-direction: column; gap: 0.25rem; padding: 0.45rem 0.65rem; background: rgba(255,255,255,0.03); border: 1px solid var(--card-border); border-radius: 4px; overflow: hidden;';
    
    // Top text row
    const topRow = document.createElement('div');
    topRow.style.cssText = 'display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; width: 100%;';

    const leftTop = document.createElement('div');
    leftTop.style.cssText = 'font-size: 0.85rem; flex: 1; min-width: 0; display: flex; align-items: center; gap: 0.45rem; overflow: hidden;';

    const indexBadge = document.createElement('span');
    indexBadge.style.cssText = 'font-weight: 700; color: var(--color-gold-bright); flex-shrink: 0;';
    indexBadge.textContent = `{a.${idx + 1}}`;
    leftTop.appendChild(indexBadge);

    if (slot.id !== null && slot.id !== undefined) {
      const lenVal = parseFloat(slot.length);
      const uomStr = slot.uom_symbol || slot.uom || (lenVal > 0 ? 'mm' : '');
      if (lenVal > 0) {
        const lenBadge = document.createElement('span');
        lenBadge.className = 'badge';
        lenBadge.style.cssText = 'background: rgba(197,160,89,0.15); border: 1px solid var(--color-gold); color: var(--color-gold); font-size: 0.75rem; padding: 0.1rem 0.4rem; border-radius: 999px; flex-shrink: 0; font-weight: 600;';
        lenBadge.textContent = `${lenVal}${uomStr}`;
        leftTop.appendChild(lenBadge);
      }

      const pnSpan = document.createElement('span');
      pnSpan.style.cssText = 'color: var(--text-primary); font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0;';
      pnSpan.textContent = slot.part_number || `Item #${slot.id}`;
      pnSpan.title = slot.part_number || `Item #${slot.id}`;
      leftTop.appendChild(pnSpan);
    } else {
      const emptySpan = document.createElement('span');
      emptySpan.style.cssText = 'color: var(--text-secondary); font-style: italic; font-size: 0.82rem;';
      emptySpan.textContent = 'Empty Slot';
      leftTop.appendChild(emptySpan);
    }
    topRow.appendChild(leftTop);
    
    // Control buttons and inputs
    const controls = document.createElement('div');
    controls.style.cssText = 'display: flex; align-items: center; gap: 0.4rem; flex-shrink: 0;';
    
    // Insert token button
    const insertBtn = document.createElement('button');
    insertBtn.type = 'button';
    insertBtn.className = 'btn btn-secondary btn-xs';
    insertBtn.style.cssText = 'font-size: 0.7rem; padding: 0.1rem 0.35rem;';
    insertBtn.textContent = `Insert`;
    insertBtn.addEventListener('click', (e) => {
      e.preventDefault();
      insertTextAtCursor(stepInputDescription, `{a.${idx + 1}}`);
      updateStepTextPreview();
    });
    controls.appendChild(insertBtn);

    if (slot.id !== null && slot.id !== undefined) {
      // Qty Input
      const qtyWrapper = document.createElement('div');
      qtyWrapper.style.cssText = 'display: flex; align-items: center; gap: 0.25rem; font-size: 0.75rem; color: var(--text-secondary);';
      
      const qtyInput = document.createElement('input');
      qtyInput.type = 'number';
      qtyInput.min = '1';
      qtyInput.value = slot.quantity || 1;
      qtyInput.style.cssText = 'width: 3rem; height: 1.5rem; border-radius: 4px; border: 1px solid var(--card-border); background: rgba(0,0,0,0.2); color: var(--text-primary); text-align: center; font-size: 0.75rem;';
      qtyInput.addEventListener('input', () => {
        let val = parseInt(qtyInput.value, 10);
        if (isNaN(val) || val < 1) val = 1;
        slot.quantity = val;
        updateStepTextPreview();
      });
      qtyWrapper.appendChild(document.createTextNode('Qty:'));
      qtyWrapper.appendChild(qtyInput);
      controls.appendChild(qtyWrapper);

      // Toll Checkbox
      const tollLabel = document.createElement('label');
      tollLabel.style.cssText = 'display: flex; align-items: center; gap: 0.25rem; font-size: 0.75rem; color: var(--text-secondary); cursor: pointer; user-select: none; margin: 0;';
      
      const tollCheckbox = document.createElement('input');
      tollCheckbox.type = 'checkbox';
      tollCheckbox.checked = slot.toll !== false;
      tollCheckbox.style.cssText = 'width: 0.95rem; height: 0.95rem; cursor: pointer;';
      tollCheckbox.addEventListener('change', () => {
        slot.toll = tollCheckbox.checked;
        updateStepTextPreview();
      });
      tollLabel.appendChild(tollCheckbox);
      tollLabel.appendChild(document.createTextNode('Toll'));
      controls.appendChild(tollLabel);

      // Clear button (make slot empty)
      const clearBtn = document.createElement('button');
      clearBtn.type = 'button';
      clearBtn.className = 'btn btn-secondary btn-xs';
      clearBtn.title = 'Clear Part';
      clearBtn.innerHTML = '<i class="fa-solid fa-eraser"></i>';
      clearBtn.addEventListener('click', (e) => {
        e.preventDefault();
        slot.id = null;
        slot.part_number = null;
        slot.description = null;
        slot.length = 0;
        renderActionItemsList();
        updateStepTextPreview();
      });
      controls.appendChild(clearBtn);
    } else {
      // Choose Part button
      const chooseBtn = document.createElement('button');
      chooseBtn.type = 'button';
      chooseBtn.className = 'btn btn-primary btn-xs';
      chooseBtn.textContent = 'Choose Part';
      chooseBtn.addEventListener('click', (e) => {
        e.preventDefault();
        openItemPicker(`fill-action-item-slot-${idx}`);
      });
      controls.appendChild(chooseBtn);
    }

    // Rearrange buttons
    const moveUpBtn = document.createElement('button');
    moveUpBtn.type = 'button';
    moveUpBtn.className = 'btn btn-secondary btn-xs';
    moveUpBtn.innerHTML = '<i class="fa-solid fa-arrow-up"></i>';
    moveUpBtn.disabled = idx === 0;
    moveUpBtn.addEventListener('click', (e) => {
      e.preventDefault();
      const temp = currentActionItems[idx];
      currentActionItems[idx] = currentActionItems[idx - 1];
      currentActionItems[idx - 1] = temp;
      renderActionItemsList();
      updateStepTextPreview();
    });
    controls.appendChild(moveUpBtn);

    const moveDownBtn = document.createElement('button');
    moveDownBtn.type = 'button';
    moveDownBtn.className = 'btn btn-secondary btn-xs';
    moveDownBtn.innerHTML = '<i class="fa-solid fa-arrow-down"></i>';
    moveDownBtn.disabled = idx === currentActionItems.length - 1;
    moveDownBtn.addEventListener('click', (e) => {
      e.preventDefault();
      const temp = currentActionItems[idx];
      currentActionItems[idx] = currentActionItems[idx + 1];
      currentActionItems[idx + 1] = temp;
      renderActionItemsList();
      updateStepTextPreview();
    });
    controls.appendChild(moveDownBtn);

    // Delete Slot button
    const deleteBtn = document.createElement('button');
    deleteBtn.type = 'button';
    deleteBtn.className = 'btn btn-danger btn-xs';
    deleteBtn.innerHTML = '<i class="fa-solid fa-trash-can"></i>';
    deleteBtn.addEventListener('click', (e) => {
      e.preventDefault();
      currentActionItems.splice(idx, 1);
      renderActionItemsList();
      updateStepTextPreview();
    });
    controls.appendChild(deleteBtn);
    
    topRow.appendChild(controls);
    row.appendChild(topRow);

    // Bottom text row (description)
    if (slot.id !== null && slot.id !== undefined) {
      const bottomRow = document.createElement('div');
      bottomRow.style.cssText = 'font-size: 0.78rem; color: var(--text-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; padding-left: 0.15rem; min-width: 0; width: 100%;';
      bottomRow.textContent = slot.description || 'No description';
      bottomRow.title = slot.description || 'No description';
      row.appendChild(bottomRow);
    }

    container.appendChild(row);
  });
}

export function renderToolsList() {
  const container = document.getElementById('tools-list-container');
  if (!container) return;
  container.innerHTML = '';
  
  if (currentToolSlots.length === 0) {
    container.innerHTML = '<div style="color: var(--text-secondary); font-size: 0.85rem; text-align: center; padding: 0.5rem; width: 100%;">No tool slots. Click "+ Add Slot".</div>';
    return;
  }
  
  currentToolSlots.forEach((slot, idx) => {
    const row = document.createElement('div');
    row.className = 'tool-item-row';
    row.style.cssText = 'display: flex; flex-direction: column; gap: 0.25rem; padding: 0.45rem 0.65rem; background: rgba(255,255,255,0.03); border: 1px solid var(--card-border); border-radius: 4px; overflow: hidden;';
    
    // Top text row
    const topRow = document.createElement('div');
    topRow.style.cssText = 'display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; width: 100%;';

    const leftTop = document.createElement('div');
    leftTop.style.cssText = 'font-size: 0.85rem; flex: 1; min-width: 0; display: flex; align-items: center; gap: 0.45rem; overflow: hidden;';

    const indexBadge = document.createElement('span');
    indexBadge.style.cssText = 'font-weight: 700; color: var(--color-gold-bright); flex-shrink: 0;';
    indexBadge.textContent = `{t.${idx + 1}}`;
    leftTop.appendChild(indexBadge);

    if (slot.id !== null && slot.id !== undefined) {
      const pnSpan = document.createElement('span');
      pnSpan.style.cssText = 'color: var(--text-primary); font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0;';
      pnSpan.textContent = slot.part_number || `Tool #${slot.id}`;
      pnSpan.title = slot.part_number || `Tool #${slot.id}`;
      leftTop.appendChild(pnSpan);
    } else {
      const emptySpan = document.createElement('span');
      emptySpan.style.cssText = 'color: var(--text-secondary); font-style: italic; font-size: 0.82rem;';
      emptySpan.textContent = 'Empty Slot';
      leftTop.appendChild(emptySpan);
    }
    topRow.appendChild(leftTop);
    
    // Control buttons and inputs
    const controls = document.createElement('div');
    controls.style.cssText = 'display: flex; align-items: center; gap: 0.4rem; flex-shrink: 0;';
    
    // Insert token button
    const insertBtn = document.createElement('button');
    insertBtn.type = 'button';
    insertBtn.className = 'btn btn-secondary btn-xs';
    insertBtn.style.cssText = 'font-size: 0.7rem; padding: 0.1rem 0.35rem;';
    insertBtn.textContent = `Insert`;
    insertBtn.addEventListener('click', (e) => {
      e.preventDefault();
      insertTextAtCursor(stepInputDescription, `{t.${idx + 1}}`);
      updateStepTextPreview();
    });
    controls.appendChild(insertBtn);

    if (slot.id !== null && slot.id !== undefined) {
      // Qty Input
      const qtyWrapper = document.createElement('div');
      qtyWrapper.style.cssText = 'display: flex; align-items: center; gap: 0.25rem; font-size: 0.75rem; color: var(--text-secondary);';
      
      const qtyInput = document.createElement('input');
      qtyInput.type = 'number';
      qtyInput.min = '1';
      qtyInput.value = slot.quantity || 1;
      qtyInput.style.cssText = 'width: 3rem; height: 1.5rem; border-radius: 4px; border: 1px solid var(--card-border); background: rgba(0,0,0,0.2); color: var(--text-primary); text-align: center; font-size: 0.75rem;';
      qtyInput.addEventListener('input', () => {
        let val = parseInt(qtyInput.value, 10);
        if (isNaN(val) || val < 1) val = 1;
        slot.quantity = val;
        updateStepTextPreview();
      });
      qtyWrapper.appendChild(document.createTextNode('Qty:'));
      qtyWrapper.appendChild(qtyInput);
      controls.appendChild(qtyWrapper);

      // Clear button (make slot empty)
      const clearBtn = document.createElement('button');
      clearBtn.type = 'button';
      clearBtn.className = 'btn btn-secondary btn-xs';
      clearBtn.title = 'Clear Tool';
      clearBtn.innerHTML = '<i class="fa-solid fa-eraser"></i>';
      clearBtn.addEventListener('click', (e) => {
        e.preventDefault();
        slot.id = null;
        slot.part_number = null;
        slot.description = null;
        renderToolsList();
        updateStepTextPreview();
      });
      controls.appendChild(clearBtn);
    } else {
      // Choose Tool button
      const chooseBtn = document.createElement('button');
      chooseBtn.type = 'button';
      chooseBtn.className = 'btn btn-primary btn-xs';
      chooseBtn.textContent = 'Choose Tool';
      chooseBtn.addEventListener('click', (e) => {
        e.preventDefault();
        openItemPicker(`fill-tool-item-slot-${idx}`);
      });
      controls.appendChild(chooseBtn);
    }

    // Rearrange buttons
    const moveUpBtn = document.createElement('button');
    moveUpBtn.type = 'button';
    moveUpBtn.className = 'btn btn-secondary btn-xs';
    moveUpBtn.innerHTML = '<i class="fa-solid fa-arrow-up"></i>';
    moveUpBtn.disabled = idx === 0;
    moveUpBtn.addEventListener('click', (e) => {
      e.preventDefault();
      const temp = currentToolSlots[idx];
      currentToolSlots[idx] = currentToolSlots[idx - 1];
      currentToolSlots[idx - 1] = temp;
      renderToolsList();
      updateStepTextPreview();
    });
    controls.appendChild(moveUpBtn);

    const moveDownBtn = document.createElement('button');
    moveDownBtn.type = 'button';
    moveDownBtn.className = 'btn btn-secondary btn-xs';
    moveDownBtn.innerHTML = '<i class="fa-solid fa-arrow-down"></i>';
    moveDownBtn.disabled = idx === currentToolSlots.length - 1;
    moveDownBtn.addEventListener('click', (e) => {
      e.preventDefault();
      const temp = currentToolSlots[idx];
      currentToolSlots[idx] = currentToolSlots[idx + 1];
      currentToolSlots[idx + 1] = temp;
      renderToolsList();
      updateStepTextPreview();
    });
    controls.appendChild(moveDownBtn);

    // Delete Slot button
    const deleteBtn = document.createElement('button');
    deleteBtn.type = 'button';
    deleteBtn.className = 'btn btn-danger btn-xs';
    deleteBtn.innerHTML = '<i class="fa-solid fa-trash-can"></i>';
    deleteBtn.addEventListener('click', (e) => {
      e.preventDefault();
      currentToolSlots.splice(idx, 1);
      renderToolsList();
      updateStepTextPreview();
    });
    controls.appendChild(deleteBtn);
    
    topRow.appendChild(controls);
    row.appendChild(topRow);

    // Bottom text row (description)
    if (slot.id !== null && slot.id !== undefined) {
      const bottomRow = document.createElement('div');
      bottomRow.style.cssText = 'font-size: 0.78rem; color: var(--text-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; padding-left: 0.15rem; min-width: 0; width: 100%;';
      bottomRow.textContent = slot.description || 'No description';
      bottomRow.title = slot.description || 'No description';
      row.appendChild(bottomRow);
    }

    container.appendChild(row);
  });
}

export async function openInstructionStepModal(editingStep = null, insertIndex = null) {
  setEditingStepId(editingStep ? editingStep.id : null);
  setInsertStepAtIndex((editingStep === null) ? (insertIndex !== null ? insertIndex : currentInstructionSteps.length) : null);
  setStepPhotoUpload(editingStep && editingStep.photo ? [...editingStep.photo] : []);

  if (instructionStepModalTitle) {
    instructionStepModalTitle.textContent = editingStep ? 'Edit Instruction Step' : 'Add Instruction Step';
  }

  // Load prefabs dynamically from the backend settings
  let templates = [];
  try {
    templates = await fetchQuickActionTemplates();
  } catch (e) {
    console.error("Failed to fetch templates, falling back to default", e);
    templates = [
      {"action": "Solder", "template": "{action} {a.1} onto {a.2} using {t.1}"},
      {"action": "Fasten", "template": "{action} {a.1} to {a.2} using {t.1}"},
      {"action": "Mount", "template": "{action} {a.1} onto {a.2}"},
      {"action": "Glue", "template": "{action} {a.1} to {a.2} with {t.1}"},
      {"action": "Inspect", "template": "{action} {a.1} on {a.2}"}
    ];
  }

  const prefabsContainer = document.getElementById('prefabs-container');
  if (prefabsContainer) {
    prefabsContainer.innerHTML = '';
    templates.forEach(t => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-secondary btn-sm btn-prefab';
      btn.setAttribute('data-action', t.action);
      btn.setAttribute('data-template', t.template);
      btn.textContent = t.action;
      btn.addEventListener('click', () => {
        if (stepInputAction) stepInputAction.value = t.action;
        if (stepInputDescription) stepInputDescription.value = t.template;
        updateStepTextPreview();
      });
      prefabsContainer.appendChild(btn);
    });
  }

  await ensureAllItemsLoaded();

  if (editingStep) {
    if (stepInputAction) stepInputAction.value = editingStep.action || '';
    if (stepInputDescription) stepInputDescription.value = editingStep.description || '';

    if (editingStep.part_slots && editingStep.part_slots.length > 0) {
      setCurrentActionItems(editingStep.part_slots.map(slot => ({ ...slot })));
    } else {
      let legacyItems = editingStep.child_items && editingStep.child_items.length > 0
        ? editingStep.child_items
        : (editingStep.child_item ? [editingStep.child_item] : []);

      let tollMap = {};
      if (editingStep.toll_map) {
        try {
          tollMap = JSON.parse(editingStep.toll_map);
        } catch (e) {}
      }

      setCurrentActionItems(legacyItems.map(child => {
        let isTolled = true;
        let qtyVal = child.quantity || editingStep.quantity || 1;
        if (tollMap && tollMap[child.id] !== undefined) {
          const entry = tollMap[child.id];
          if (typeof entry === 'object' && entry !== null) {
            isTolled = entry.toll !== false;
            qtyVal = entry.qty !== undefined ? entry.qty : qtyVal;
          } else {
            isTolled = entry !== false;
          }
        } else {
          isTolled = editingStep.toll !== undefined ? editingStep.toll : true;
        }
        return {
          id: child.id,
          part_number: child.part_number,
          description: child.description || '',
          toll: isTolled,
          quantity: qtyVal
        };
      }));
    }

    if (editingStep.tool_slots && editingStep.tool_slots.length > 0) {
      setCurrentToolSlots(editingStep.tool_slots.map(slot => ({ ...slot })));
    } else if (editingStep.tool) {
      setCurrentToolSlots([{
        id: editingStep.tool.id,
        part_number: editingStep.tool.part_number,
        description: editingStep.tool.description || '',
        quantity: 1
      }]);
    } else {
      setCurrentToolSlots([]);
    }
  } else {
    if (stepInputAction) stepInputAction.value = 'Assemble';
    if (stepInputDescription) stepInputDescription.value = '{action} {a.1} using {t.1}';
    setCurrentActionItems([]);
    setCurrentToolSlots([]);
  }

  renderActionItemsList();
  renderToolsList();
  renderStepPhotoPreview();
  updateStepTextPreview();

  if (instructionStepModal) {
    instructionStepModal.style.display = 'flex';
    instructionStepModal.classList.add('open');
  }
}

export function renderStepPhotoPreview() {
  if (!stepPhotoPreview) return;
  stepPhotoPreview.innerHTML = '';
  if (!stepPhotoUpload || stepPhotoUpload.length === 0) {
    stepPhotoPreview.innerHTML = '<span style="color: var(--text-secondary); font-size: 0.85rem;">No photos attached.</span>';
  } else {
    stepPhotoUpload.forEach((img, idx) => {
      const card = document.createElement('div');
      card.style.cssText = 'position: relative; display: inline-block; width: 60px; height: 60px; border-radius: 4px; border: 1px solid var(--card-border); overflow: hidden;';
      
      const image = document.createElement('img');
      image.src = img.url;
      image.style.cssText = 'width: 100%; height: 100%; object-fit: cover;';
      
      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.innerHTML = '<i class="fa-solid fa-trash-can"></i>';
      delBtn.style.cssText = 'position: absolute; top: 2px; right: 2px; background: rgba(0,0,0,0.6); color: var(--color-danger); border: none; border-radius: 3px; width: 18px; height: 18px; display: flex; align-items: center; justify-content: center; font-size: 0.65rem; cursor: pointer; padding: 0;';
      
      delBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        showConfirmModal(
          'Remove Photo',
          'Are you sure you want to remove this photo?',
          `<img src="${escapeHtml(img.url)}" style="max-height: 200px; border-radius: 4px;" alt="Preview" />`,
          () => {
            stepPhotoUpload.splice(idx, 1);
            renderStepPhotoPreview();
            showToast('Photo removed.');
          }
        );
      });
      
      card.appendChild(image);
      card.appendChild(delBtn);
      stepPhotoPreview.appendChild(card);
    });
  }
}

export function initInstructionEventListeners() {
  initItemPicker();
  if (btnAddInstructionSet) {
    btnAddInstructionSet.addEventListener('click', async () => {
      if (!currentItemId) return;
      await withBusy(btnAddInstructionSet, async () => {
        const sets = await fetchInstructionSets(currentItemId);
        const setIndices = sets.map(s => s.set_index);
        const nextIdx = setIndices.length > 0 ? Math.max(...setIndices) + 1 : 1;
        openAssemblyInstructionsView(currentItemId, nextIdx);
      }, '<i class="fa-solid fa-spinner fa-spin"></i> Loading...');
    });
  }

  if (btnBackFromInstructions) {
    btnBackFromInstructions.addEventListener('click', () => {
      if (assemblyInstructionsView) assemblyInstructionsView.style.display = 'none';
      if (currentItemId) {
        showItemPage(currentItemId);
      } else {
        showExplorerPage();
      }
    });
  }

  if (btnDeleteInstructionSet) {
    btnDeleteInstructionSet.addEventListener('click', () => {
      if (!currentInstructionParentId || !currentInstructionSetIndex) return;
      // Pass '' as previewHtml (3rd arg), async handler as onAccept (4th arg)
      showConfirmModal(
        'Delete Instruction Set',
        `Are you sure you want to delete entire Instruction Set #${currentInstructionSetIndex}?`,
        '',
        async () => {
          const restoreBtn = setButtonLoading(btnDeleteInstructionSet, '<i class="fa-solid fa-spinner fa-spin"></i>');
          try {
            showToast('Deleting instruction set...');
            await deleteInstructionSet(currentInstructionParentId, currentInstructionSetIndex);
            showItemPage(currentInstructionParentId);
          } catch (e) {
            showToast(e.message, 'error');
            restoreBtn();
          }
        }
      );
    });
  }

  if (btnAddStep) {
    btnAddStep.addEventListener('click', () => openInstructionStepModal());
  }

  const closeStepModal = () => {
    if (instructionStepModal) {
      instructionStepModal.style.display = 'none';
      instructionStepModal.classList.remove('open');
    }
  };

  if (btnCloseInstructionStepModal) btnCloseInstructionStepModal.addEventListener('click', closeStepModal);
  if (btnCancelInstructionStep) btnCancelInstructionStep.addEventListener('click', closeStepModal);

  // Handle variables button insertions
  document.querySelectorAll('.btn-var-insert').forEach(btn => {
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      const variable = btn.getAttribute('data-var');
      if (stepInputDescription && variable) {
        insertTextAtCursor(stepInputDescription, variable);
        updateStepTextPreview();
      }
    });
  });

  document.querySelectorAll('.btn-prefab').forEach(btn => {
    btn.addEventListener('click', () => {
      const act = btn.getAttribute('data-action');
      const tpl = btn.getAttribute('data-template');
      if (stepInputAction && act) stepInputAction.value = act;
      if (stepInputDescription && tpl) stepInputDescription.value = tpl;
      updateStepTextPreview();
    });
  });

  [stepInputAction, stepInputQty, stepInputTool, stepInputDescription].forEach(input => {
    if (input) {
      input.addEventListener('input', updateStepTextPreview);
      input.addEventListener('change', updateStepTextPreview);
    }
  });

  if (btnUploadStepPhoto && stepInputPhotoFile) {
    btnUploadStepPhoto.addEventListener('click', () => stepInputPhotoFile.click());
    stepInputPhotoFile.addEventListener('change', async (e) => {
      const files = Array.from(e.target.files);
      if (files.length === 0) return;
      try {
        showToast(`Uploading ${files.length} photo(s)...`);
        for (const file of files) {
          const uploaded = await uploadDatasheet(file);
          stepPhotoUpload.push(uploaded);
        }
        renderStepPhotoPreview();
        showToast('Photo(s) uploaded successfully!');
      } catch (err) {
        showToast(err.message, 'error');
      }
      stepInputPhotoFile.value = '';
    });
  }

  if (btnSaveInstructionStep) {
    btnSaveInstructionStep.addEventListener('click', async () => {
      if (!currentInstructionParentId || !currentInstructionSetIndex) return;

      const action = stepInputAction ? stepInputAction.value.trim() : '';
      const description = stepInputDescription ? stepInputDescription.value.trim() : '';

      const filledPartSlots = currentActionItems.filter(s => s.id !== null && s.id !== undefined);
      if (filledPartSlots.length === 0) {
        showToast('Please add and select at least one Action Item.', 'error');
        return;
      }

      const child_item_ids = filledPartSlots.map(item => item.id);
      const child_item_id = child_item_ids[0] || null;

      const filledToolSlots = currentToolSlots.filter(s => s.id !== null && s.id !== undefined);
      const tool_ids = filledToolSlots.map(item => item.id);
      const tool_id = tool_ids[0] || null;

      const toll_map = JSON.stringify(currentActionItems.map(item => ({
        edge_id: item.edge_id || null,
        item_id: item.id,
        toll: item.toll !== false,
        qty: item.quantity || 1,
        length: item.length || 0
      })));

      const tool_map = JSON.stringify(currentToolSlots.map(slot => ({
        id: slot.id,
        quantity: slot.quantity || 1
      })));

      const payload = {
        action,
        description,
        child_item_id,
        child_item_ids,
        tool_id,
        tool_ids,
        toll_map,
        tool_map,
        photo: stepPhotoUpload
      };

      await withBusy(btnSaveInstructionStep, async () => {
        try {
          showToast('Saving step...');
          if (editingStepId) {
            await updateInstructionStep(editingStepId, payload);
          } else {
            const newStep = await createInstructionStep(currentInstructionParentId, currentInstructionSetIndex, payload);
            if (insertStepAtIndex !== null && insertStepAtIndex !== undefined && insertStepAtIndex < currentInstructionSteps.length) {
              const stepIds = currentInstructionSteps.map(s => s.id);
              stepIds.splice(insertStepAtIndex, 0, newStep.id);
              await reorderInstructionSteps(currentInstructionParentId, currentInstructionSetIndex, stepIds);
            }
          }
          closeStepModal();
          await renderInstructionSetDetailsView();
          showToast('Step saved!');
        } catch (err) {
          showToast(err.message, 'error');
        }
      }, '<i class="fa-solid fa-spinner fa-spin"></i> Saving...');
    });
  }
}
