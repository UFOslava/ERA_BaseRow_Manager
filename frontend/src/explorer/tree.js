import { fetchBomTree } from '../api.js';
import { escapeHtml } from '../escape.js';
import { canonicalStateName, lookupByState } from '../states.js';
import { openAddChildModal, openEditAssemblyModal } from './assembly-modal.js';
import { loadDefaultView, refreshData } from './data.js';
import { fullTreeCache, setFullTreeCache, treeContainer } from './dom.js';
import {
  applyFilterAndRender, compareItemsWithDirectMatchPriority, itemMatchesQuery, renderHiddenMatchesNotice
} from './filters.js';
import { navigateToItem } from './router.js';
import { tbdBadgeHtml } from './tbd.js';
import { hasNumericChar, highlightText, isDirectPnOrSearchHelperMatch, matchedFields } from './search.js';
import {
  allItems, autoExpandedNodes, categoryRules, currentViewMode, disabledCategories, disabledStates,
  expandedNodes, filteredTree, filterHasChildren, filterHasParents, isDefaultMode, isExplicitSearch,
  itemHasChildrenSet, parentCountsMap, problemsCountMap, rawTree, searchMode, searchQuery, tbdMap,
  setCurrentViewMode, setIsDefaultMode, STATE_COLORS
} from './state.js';
// Explorer tree and flat BOM views: rendering, counts, revisions and sorting.

export function getItemState(item) {
  if (!item) return 'Unknown';
  const stateObj = item["State"] !== undefined ? item["State"] : item.state;
  if (!stateObj) return 'Unknown';
  if (Array.isArray(stateObj) && stateObj.length > 0) {
    return (stateObj[0] && stateObj[0].value) ? stateObj[0].value : (typeof stateObj[0] === 'object' ? stateObj[0].name : String(stateObj[0]));
  } else if (typeof stateObj === 'object') {
    return stateObj.value || stateObj.name || 'Unknown';
  }
  return String(stateObj);
}

export function getStateColor(stateName) {
  if (!stateName) return STATE_COLORS['Unknown'] || '#8e9095';
  return lookupByState(STATE_COLORS, stateName) || STATE_COLORS['Unknown'] || '#8e9095';
}

export function applyRevisionTagStateColor(tag, stateName, isActive = false) {
  if (!tag) return;
  const sName = stateName || 'Unknown';
  const stateColor = getStateColor(sName);
  tag.style.borderColor = stateColor;
  tag.style.color = stateColor;
  tag.style.backgroundColor = isActive ? `${stateColor}38` : `${stateColor}18`;
  if (isActive) {
    tag.style.fontWeight = '700';
    tag.style.boxShadow = `0 0 4px ${stateColor}40`;
  }
}

export function getViewMode() { return currentViewMode; }

export function setViewMode(mode, triggerRender = true) {
  setCurrentViewMode(mode);
  updateViewModeUI();
  if (triggerRender) {
    if (currentViewMode === 'flat') {
      if (allItems.length === 0 && isDefaultMode) {
        setIsDefaultMode(false);
        refreshData();
      } else {
        renderFlatBomTable();
      }
    } else {
      if (isDefaultMode) {
        loadDefaultView(true);
      } else {
        applyFilterAndRender();
      }
    }
  }
}

export function updateViewModeUI() {
  if (typeof document === 'undefined') return;
  const pageTitle = document.getElementById('page-title') || document.querySelector('.page-title');
  const btnViewNested = document.getElementById('btn-view-nested');
  const btnViewFlat = document.getElementById('btn-view-flat');
  const menuItemNested = document.getElementById('menu-item-nested');
  const menuItemFlat = document.getElementById('menu-item-flat');
  const headerColDesc = document.getElementById('header-col-desc');
  const headerColQty = document.getElementById('header-col-qty');

  if (pageTitle) pageTitle.textContent = 'BOM';

  if (currentViewMode === 'flat') {
    if (btnViewNested) btnViewNested.classList.remove('active');
    if (btnViewFlat) btnViewFlat.classList.add('active');
    if (menuItemNested) menuItemNested.classList.remove('active');
    if (menuItemFlat) menuItemFlat.classList.add('active');
    if (headerColDesc) headerColDesc.textContent = 'Part Description';
    if (headerColQty) headerColQty.textContent = 'Assemblies';
  } else {
    if (btnViewNested) btnViewNested.classList.add('active');
    if (btnViewFlat) btnViewFlat.classList.remove('active');
    if (menuItemNested) menuItemNested.classList.add('active');
    if (menuItemFlat) menuItemFlat.classList.remove('active');
    if (headerColDesc) headerColDesc.textContent = 'Part Description (Hierarchy)';
    if (headerColQty) headerColQty.textContent = 'Quantity';
  }
}

export async function ensureNodeChildrenLoaded(node) {
  if (node.children && node.children.length > 0) {
    return;
  }
  if (!fullTreeCache) {
    setFullTreeCache(await fetchBomTree());
  }
  
  const foundNode = findNodeInTree(fullTreeCache, node.id);
  if (foundNode && foundNode.children) {
    node.children = foundNode.children;
  }
}

export function findNodeInTree(nodes, id) {
  for (const n of nodes) {
    if (n.id === id) return n;
    if (n.children && n.children.length > 0) {
      const found = findNodeInTree(n.children, id);
      if (found) return found;
    }
  }
  return null;
}

export function renderTreeTable() {
  const activeTreeContainer = document.getElementById('tree-container') || treeContainer;
  if (!activeTreeContainer) return;
  activeTreeContainer.innerHTML = '';
  
  if (filteredTree.length === 0) {
    const isFilterActive = disabledCategories.size > 0 || disabledStates.size > 0;
    const isSearchActive = searchQuery.length >= 4 || isExplicitSearch;
    if (!isFilterActive && !isSearchActive && !isDefaultMode) {
      activeTreeContainer.innerHTML = '<div class="loading-spinner">Please apply a filter or search to load BOM.</div>';
    } else {
      activeTreeContainer.innerHTML = '<div class="loading-spinner">No matching parts found.</div>';
    }
    return;
  }

  const fragment = document.createDocumentFragment();
  
  function traverseAndRender(node, level, path) {
    const hasChildren = (node.children && node.children.length > 0) || Boolean(node.has_children);
    const isExpanded = expandedNodes.has(path) || autoExpandedNodes.has(path);
    
    const rowEl = document.createElement('div');
    rowEl.className = 'tree-row';
    if (node.isDisabledCategory) {
      rowEl.classList.add('disabled-row');
    }
    
    // Slide menu element
    const menuEl = document.createElement('div');
    menuEl.className = 'row-action-menu';
    
    const plusBtn = document.createElement('button');
    plusBtn.className = 'row-menu-btn enabled';
    plusBtn.textContent = '+';
    plusBtn.title = 'Add Child to Assembly';
    plusBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      openAddChildModal(node.id);
    });
    
    menuEl.appendChild(plusBtn);

    if (level > 0 && node.edge_id) {
      const editBtn = document.createElement('button');
      editBtn.className = 'row-menu-btn enabled';
      editBtn.innerHTML = '<i class="fa-solid fa-pencil"></i>';
      editBtn.title = 'Edit Assembly Properties';
      editBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        openEditAssemblyModal(node);
      });
      menuEl.appendChild(editBtn);
    }
    
    const openBtn = document.createElement('button');
    openBtn.className = 'row-menu-btn enabled';
    openBtn.innerHTML = '<i class="fa-solid fa-up-right-from-square"></i>';
    openBtn.title = 'Open Item Details';
    
    openBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      navigateToItem(getLatestRevisionId(node.part_number, node.id));
    });
    
    menuEl.appendChild(openBtn);
    rowEl.appendChild(menuEl);
    
    // Single click handler to toggle menu open/close
    rowEl.addEventListener('click', (e) => {
      if (e.target.closest('.node-toggle') || e.target.closest('.row-menu-btn') || e.target.closest('.revision-tag')) return;
      
      const isCurrentlyOpen = rowEl.classList.contains('menu-open');
      
      const openRows = treeContainer.querySelectorAll('.tree-row.menu-open');
      openRows.forEach(r => {
        if (r !== rowEl) r.classList.remove('menu-open');
      });
      
      if (isCurrentlyOpen) {
        rowEl.classList.remove('menu-open');
      } else {
        rowEl.classList.add('menu-open');
      }
    });
    
    rowEl.addEventListener('dblclick', (e) => {
      if (e.target.closest('.node-toggle') || e.target.closest('.row-menu-btn') || e.target.closest('.revision-tag')) return;
      navigateToItem(getLatestRevisionId(node.part_number, node.id));
    });
    
    const descCol = document.createElement('div');
    descCol.className = 'col-desc';
    descCol.style.paddingLeft = `${level * 24}px`;
    
    const toggleSpan = document.createElement('span');
    toggleSpan.className = `node-toggle ${hasChildren ? '' : 'hidden-toggle'} ${isExpanded ? 'expanded' : ''}`;
    toggleSpan.textContent = isExpanded ? '▼' : '▶';
    
    if (hasChildren) {
      toggleSpan.addEventListener('click', async (e) => {
        e.stopPropagation();
        if ((!node.children || node.children.length === 0) && node.has_children) {
          toggleSpan.textContent = '⏳';
          try {
            await ensureNodeChildrenLoaded(node);
          } catch (err) {
            toggleSpan.textContent = '▶';
            return;
          }
        }
        if (expandedNodes.has(path)) {
          expandedNodes.delete(path);
        } else {
          expandedNodes.add(path);
        }
        renderTreeTable();
      });
    }
    
    const textSpan = document.createElement('span');
    textSpan.className = 'node-text';
    textSpan.innerHTML = highlightText(node.description || '', node.isMatch ? searchQuery : '');
    
    const stateName = node.state || 'Unknown';
    const stateColor = lookupByState(STATE_COLORS, stateName) || STATE_COLORS['Unknown'];
    const stateDot = document.createElement('span');
    stateDot.className = 'category-color-dot';
    stateDot.style.backgroundColor = stateColor;
    stateDot.style.flexShrink = '0';
    stateDot.title = `Status: ${canonicalStateName(stateName)}`;
    
    descCol.appendChild(toggleSpan);
    descCol.appendChild(stateDot);
    descCol.appendChild(textSpan);
    
    const pnCol = document.createElement('div');
    pnCol.className = 'col-pn';
    
    const pnSpan = document.createElement('span');
    pnSpan.className = 'pn-number';
    pnSpan.innerHTML = highlightText(node.part_number || '', node.isMatch ? searchQuery : '');
    pnCol.appendChild(pnSpan);
    
    const revs = getRevisionsForPN(node.part_number, node);
    if (revs.length > 0) {
      const revsContainer = document.createElement('span');
      revsContainer.className = 'pn-revisions-container';
      revsContainer.style.marginLeft = '0.5rem';
      revsContainer.style.display = 'inline-flex';
      revsContainer.style.gap = '0.25rem';
      revsContainer.style.alignItems = 'center';
      
      const maxToShow = 3;
      const totalRevs = revs.length;
      
      if (totalRevs > maxToShow) {
        const dots = document.createElement('span');
        dots.className = 'pn-rev-dots';
        dots.textContent = '...';
        dots.style.color = 'var(--text-secondary)';
        dots.style.marginRight = '0.1rem';
        revsContainer.appendChild(dots);
      }
      
      const startIdx = Math.max(0, totalRevs - maxToShow);
      const latestRevs = revs.slice(startIdx);
      
      latestRevs.forEach(revItem => {
        const tag = document.createElement('span');
        tag.className = 'revision-tag';
        tag.textContent = revItem.revision || 'N/A';
        tag.style.padding = '0.05rem 0.25rem';
        tag.style.fontSize = '0.65rem';
        tag.style.lineHeight = '1';
        
        const isActive = revItem.id === node.id;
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
          navigateToItem(revItem.id);
        });
        
        revsContainer.appendChild(tag);
      });
      
      pnCol.appendChild(revsContainer);
    }
    
    const qtyCol = document.createElement('div');
    qtyCol.className = 'col-qty';
    qtyCol.textContent = node.quantity_label || 'Root';
    
    const probCol = document.createElement('div');
    probCol.className = 'col-problems';
    
    const count = node.problems_count;
    if (count === null) {
      probCol.innerHTML = '<span class="prob-badge unknown">? Scanning</span>';
    } else if (count === 0) {
      probCol.innerHTML = '<span class="prob-badge ok">✓ Ok</span>';
    } else {
      probCol.innerHTML = `<span class="prob-badge error">⚠️ ${count} ${count === 1 ? 'issue' : 'issues'}</span>`;
    }
    probCol.insertAdjacentHTML('beforeend', tbdBadgeHtml(node.tbd));
    
    // Wrap columns into content wrapper
    const contentWrapper = document.createElement('div');
    contentWrapper.className = 'row-content-wrapper';
    
    contentWrapper.appendChild(descCol);
    contentWrapper.appendChild(pnCol);
    contentWrapper.appendChild(qtyCol);
    contentWrapper.appendChild(probCol);
    
    rowEl.appendChild(contentWrapper);
    
    fragment.appendChild(rowEl);
    
    if (hasChildren && isExpanded) {
      node.children.forEach(child => {
        traverseAndRender(child, level + 1, `${path}/${child.id}`);
      });
    }
  }

  filteredTree.forEach(root => {
    traverseAndRender(root, 0, String(root.id));
  });
  
  activeTreeContainer.appendChild(fragment);
}

export function updateParentCounts(nodes) {
  parentCountsMap.clear();
  function traverse(node) {
    if (!node) return;
    if (node.children && node.children.length > 0) {
      for (const child of node.children) {
        const childId = Number(child.id);
        if (!parentCountsMap.has(childId)) {
          parentCountsMap.set(childId, new Set());
        }
        parentCountsMap.get(childId).add(Number(node.id));
        traverse(child);
      }
    }
  }
  (nodes || []).forEach(traverse);
}

export function updateChildrenSet(nodes) {
  itemHasChildrenSet.clear();
  function traverse(node) {
    if (!node) return;
    if (node.children && node.children.length > 0) {
      itemHasChildrenSet.add(Number(node.id));
      node.children.forEach(traverse);
    }
  }
  (nodes || []).forEach(traverse);
}

export function updateProblemsCountMap(nodes) {
  if (!nodes) return;
  function traverse(node) {
    if (!node) return;
    if (node.id !== undefined && node.id !== null) {
      problemsCountMap.set(Number(node.id), node.problems_count !== undefined ? node.problems_count : null);
      if (node.tbd) tbdMap.set(Number(node.id), node.tbd);
    }
    if (node.children && node.children.length > 0) {
      node.children.forEach(traverse);
    }
  }
  nodes.forEach(traverse);
}

export function getParentAssemblyCount(itemId) {
  const id = Number(itemId);
  if (parentCountsMap.has(id)) {
    return parentCountsMap.get(id).size;
  }
  const it = (allItems || []).find(x => Number(x.id) === id);
  if (it && Array.isArray(it.containing_items)) {
    return it.containing_items.length;
  }
  return 0;
}

export function getPnTagFromPn(pn) {
  if (!pn) return { name: 'Unknown', color: '#8e9095' };
  const prefix = pn.split('-')[0];
  const rule = categoryRules[prefix];
  if (rule && rule.name) {
    return { name: rule.name, color: rule.color || '#8e9095' };
  }
  return { name: 'Unknown', color: '#8e9095' };
}

export function normalizeItemForTree(item) {
  if (!item) return {};
  const pn = item.part_number || item["Part Number"] || item.pn || '';
  const desc = item.description || item["Item description"] || item["Description"] || item.desc || '';
  const rev = item.revision || item["Revision"] || item.rev || '';
  const searchHelper = item.search_helper || item["Search helper"] || item["Search Helper"] || '';
  const extPn = item.external_pn || item["External PN"] || item["External Part Number"] || '';
  const notes = item.notes || item["Notes"] || '';
  
  let stateVal = 'Unknown';
  const rawState = item.state || item.State;
  if (rawState) {
    if (Array.isArray(rawState) && rawState.length > 0) {
      stateVal = rawState[0]?.value || (typeof rawState[0] === 'object' ? rawState[0].name : rawState[0]) || 'Unknown';
    } else if (typeof rawState === 'object') {
      stateVal = rawState.value || rawState.name || 'Unknown';
    } else {
      stateVal = String(rawState);
    }
  }

  const pnTag = item.pn_tag || getPnTagFromPn(pn);

  return {
    id: item.id,
    part_number: pn,
    revision: rev,
    description: desc,
    search_helper: searchHelper,
    external_pn: extPn,
    notes: notes,
    full_pn: item.full_pn || item["Full PN"] || '',
    manufacturer: item.manufacturer || item.Manufacturer || '',
    pcb_symbol: item.pcb_symbol || item["PCB Symbol"] || '',
    state: stateVal,
    pn_tag: pnTag,
    has_children: item.has_children,
    has_parents: item.has_parents,
    problems_count: item.problems_count,
    tbd: item.tbd || null,
    children: item.children || []
  };
}

// Small line under a search hit naming the field that matched, when the
// match is not visible in the description or part number.
export function renderSearchHitLine(item) {
  if (!searchQuery) return null;
  const hidden = matchedFields(item, searchQuery).filter(f => !['description', 'pn', 'full_pn', 'revision'].includes(f.key));
  const visible = matchedFields(item, searchQuery).some(f => ['description', 'pn'].includes(f.key));
  if (visible || hidden.length === 0) return null;
  const line = document.createElement('span');
  line.className = 'search-hit-field';
  line.innerHTML = hidden.slice(0, 2)
    .map(f => `${escapeHtml(f.label)}: ${highlightText(f.value.length > 80 ? f.value.slice(0, 80) + '…' : f.value, searchQuery)}`)
    .join(' · ');
  return line;
}

export function renderFlatBomTable() {
  const activeTreeContainer = document.getElementById('tree-container') || treeContainer;
  if (!activeTreeContainer) return;
  activeTreeContainer.innerHTML = '';

  const itemsToUse = (allItems && allItems.length > 0) ? allItems : (rawTree || []);

  if (!itemsToUse || itemsToUse.length === 0) {
    activeTreeContainer.innerHTML = '<div class="loading-spinner">No matching parts found.</div>';
    return;
  }

  const normalized = itemsToUse.map(normalizeItemForTree);

  // Filter first, then collapse revisions: collapsing first hid every older
  // revision before the search or state filter ever saw it.
  const passesDrawerFilters = (item) => {
    const catName = (item.pn_tag && item.pn_tag.name) || 'Unknown';
    if (disabledCategories.has(catName)) return false;
    const stateName = item.state || 'Unknown';
    if (disabledStates.has(stateName)) return false;
    if (filterHasParents !== null) {
      const hasParents = getParentAssemblyCount(item.id) > 0;
      if (hasParents !== filterHasParents) return false;
    }
    if (filterHasChildren !== null) {
      const hasChildren = itemHasChildrenSet.has(Number(item.id)) || Boolean(item.has_children);
      if (hasChildren !== filterHasChildren) return false;
    }
    return true;
  };
  const searchHits = searchQuery
    ? normalized.filter(item => itemMatchesQuery(item, searchQuery, searchMode))
    : normalized;
  // Filter: only matching items displayed (no grayed out items in Flat BOM)
  const matching = filterDuplicateRevisions(searchHits.filter(passesDrawerFilters));
  const hiddenByFilters = searchQuery
    ? filterDuplicateRevisions(searchHits).length - matching.length
    : 0;

  matching.sort((a, b) => compareItemsWithDirectMatchPriority(a, b, searchQuery));

  if (hiddenByFilters > 0) {
    activeTreeContainer.appendChild(renderHiddenMatchesNotice(hiddenByFilters));
  }

  if (matching.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'loading-spinner';
    empty.textContent = 'No matching parts found.';
    activeTreeContainer.appendChild(empty);
    return;
  }

  const fragment = document.createDocumentFragment();
  matching.forEach(item => {
    const rowEl = renderFlatBomRow(item);
    fragment.appendChild(rowEl);
  });

  activeTreeContainer.appendChild(fragment);
}

export function renderFlatBomRow(item) {
  const rowEl = document.createElement('div');
  rowEl.className = 'tree-row';

  // Slide menu element
  const menuEl = document.createElement('div');
  menuEl.className = 'row-action-menu';

  const plusBtn = document.createElement('button');
  plusBtn.className = 'row-menu-btn enabled';
  plusBtn.textContent = '+';
  plusBtn.title = 'Add Child to Assembly';
  plusBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    openAddChildModal(item.id);
  });
  menuEl.appendChild(plusBtn);

  const openBtn = document.createElement('button');
  openBtn.className = 'row-menu-btn enabled';
  openBtn.innerHTML = '<i class="fa-solid fa-up-right-from-square"></i>';
  openBtn.title = 'Open Item Details';
  openBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    navigateToItem(getLatestRevisionId(item.part_number, item.id));
  });
  menuEl.appendChild(openBtn);
  rowEl.appendChild(menuEl);

  // Single click handler to toggle menu open/close
  rowEl.addEventListener('click', (e) => {
    if (e.target.closest('.node-toggle') || e.target.closest('.row-menu-btn') || e.target.closest('.revision-tag')) return;
    const isCurrentlyOpen = rowEl.classList.contains('menu-open');
    const openRows = (document.getElementById('tree-container') || treeContainer).querySelectorAll('.tree-row.menu-open');
    openRows.forEach(r => {
      if (r !== rowEl) r.classList.remove('menu-open');
    });
    if (isCurrentlyOpen) {
      rowEl.classList.remove('menu-open');
    } else {
      rowEl.classList.add('menu-open');
    }
  });

  rowEl.addEventListener('dblclick', (e) => {
    if (e.target.closest('.node-toggle') || e.target.closest('.row-menu-btn') || e.target.closest('.revision-tag')) return;
    navigateToItem(getLatestRevisionId(item.part_number, item.id));
  });

  const descCol = document.createElement('div');
  descCol.className = 'col-desc';
  descCol.style.paddingLeft = '0px';

  const stateName = item.state || 'Unknown';
  const stateColor = lookupByState(STATE_COLORS, stateName) || STATE_COLORS['Unknown'];
  const stateDot = document.createElement('span');
  stateDot.className = 'category-color-dot';
  stateDot.style.backgroundColor = stateColor;
  stateDot.style.flexShrink = '0';
  stateDot.title = `Status: ${canonicalStateName(stateName)}`;

  const textSpan = document.createElement('span');
  textSpan.className = 'node-text';
  textSpan.innerHTML = highlightText(item.description || '', searchQuery);

  descCol.appendChild(stateDot);
  descCol.appendChild(textSpan);
  const hitLine = renderSearchHitLine(item);
  if (hitLine) descCol.appendChild(hitLine);

  const pnCol = document.createElement('div');
  pnCol.className = 'col-pn';

  const pnSpan = document.createElement('span');
  pnSpan.className = 'pn-number';
  pnSpan.innerHTML = highlightText(item.part_number || '', searchQuery);
  pnCol.appendChild(pnSpan);

  const revs = getRevisionsForPN(item.part_number, item);
  if (revs.length > 0) {
    const revsContainer = document.createElement('span');
    revsContainer.className = 'pn-revisions-container';
    revsContainer.style.marginLeft = '0.5rem';
    revsContainer.style.display = 'inline-flex';
    revsContainer.style.gap = '0.25rem';
    revsContainer.style.alignItems = 'center';

    const maxToShow = 3;
    const totalRevs = revs.length;

    if (totalRevs > maxToShow) {
      const dots = document.createElement('span');
      dots.className = 'pn-rev-dots';
      dots.textContent = '...';
      dots.style.color = 'var(--text-secondary)';
      dots.style.marginRight = '0.1rem';
      revsContainer.appendChild(dots);
    }

    const startIdx = Math.max(0, totalRevs - maxToShow);
    const latestRevs = revs.slice(startIdx);

    latestRevs.forEach(revItem => {
      const tag = document.createElement('span');
      tag.className = 'revision-tag';
      tag.textContent = revItem.revision || 'N/A';
      tag.style.padding = '0.05rem 0.25rem';
      tag.style.fontSize = '0.65rem';
      tag.style.lineHeight = '1';

      const isActive = revItem.id === item.id;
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
        navigateToItem(revItem.id);
      });

      revsContainer.appendChild(tag);
    });

    pnCol.appendChild(revsContainer);
  }

  const qtyCol = document.createElement('div');
  qtyCol.className = 'col-qty';
  const parentCount = getParentAssemblyCount(item.id);
  qtyCol.textContent = String(parentCount);

  const probCol = document.createElement('div');
  probCol.className = 'col-problems';

  const count = item.problems_count !== undefined && item.problems_count !== null ? item.problems_count : (problemsCountMap.has(Number(item.id)) ? problemsCountMap.get(Number(item.id)) : null);
  if (count === null) {
    probCol.innerHTML = '<span class="prob-badge unknown">? Scanning</span>';
  } else if (count === 0) {
    probCol.innerHTML = '<span class="prob-badge ok">✓ Ok</span>';
  } else {
    probCol.innerHTML = `<span class="prob-badge error">⚠️ ${count} ${count === 1 ? 'issue' : 'issues'}</span>`;
  }
  probCol.insertAdjacentHTML('beforeend', tbdBadgeHtml(item.tbd || tbdMap.get(Number(item.id))));

  const contentWrapper = document.createElement('div');
  contentWrapper.className = 'row-content-wrapper';
  contentWrapper.appendChild(descCol);
  contentWrapper.appendChild(pnCol);
  contentWrapper.appendChild(qtyCol);
  contentWrapper.appendChild(probCol);

  rowEl.appendChild(contentWrapper);
  return rowEl;
}

export function getItemRevision(id) {
  const item = allItems.find(i => i.id === id);
  if (item) {
    return item["Revision"] || item.revision || '';
  }
  const treeNode = findNodeInTree(rawTree, id);
  if (treeNode) {
    return treeNode.revision || treeNode["Revision"] || '';
  }
  return '';
}

export function getRevisionsForPN(partNumber, currentNode = null) {
  if (!partNumber) return [];
  let itemsSource = (allItems && allItems.length > 0) ? allItems : (rawTree || []);
  const revs = itemsSource
    .filter(item => (item["Part Number"] || item.part_number) === partNumber)
    .map(item => ({
      id: item.id,
      revision: item["Revision"] || item.revision || '',
      state: getItemState(item)
    }));

  if (revs.length === 0 && currentNode) {
    const fallbackRev = currentNode.revision || currentNode["Revision"] || '';
    if (fallbackRev || currentNode.id) {
      revs.push({
        id: currentNode.id,
        revision: fallbackRev,
        state: getItemState(currentNode)
      });
    }
  }

  revs.sort((a, b) => {
    const revA = a.revision;
    const revB = b.revision;
    if (revA.length !== revB.length) {
      return revA.length - revB.length;
    }
    return revA.localeCompare(revB);
  });
  return revs;
}

export function getLatestRevisionId(partNumber, fallbackId) {
  const revs = getRevisionsForPN(partNumber);
  if (revs.length > 0) {
    return revs[revs.length - 1].id;
  }
  return fallbackId;
}

export function filterDuplicateRevisions(nodes) {
  if (!nodes || nodes.length === 0) return [];
  
  const groups = {};
  nodes.forEach(node => {
    const pn = node.part_number || node["Part Number"];
    if (!pn) {
      const uniqueKey = `unique_${node.id}`;
      groups[uniqueKey] = [node];
    } else {
      if (!groups[pn]) {
        groups[pn] = [];
      }
      groups[pn].push(node);
    }
  });
  
  const result = [];
  for (const pn in groups) {
    const groupNodes = groups[pn];
    if (groupNodes.length === 1) {
      result.push(groupNodes[0]);
    } else {
      groupNodes.sort((a, b) => {
        const revA = a.revision || getItemRevision(a.id);
        const revB = b.revision || getItemRevision(b.id);
        if (revA.length !== revB.length) {
          return revA.length - revB.length;
        }
        return revA.localeCompare(revB);
      });
      result.push(groupNodes[groupNodes.length - 1]);
    }
  }
  return result;
}

export function sortTreeNodesRecursively(nodes) {
  if (!nodes || nodes.length === 0) return [];
  
  const filteredNodes = filterDuplicateRevisions(nodes);
  
  filteredNodes.forEach(node => {
    if (node.children && node.children.length > 0) {
      node.children = sortTreeNodesRecursively(node.children);
    }
  });
  
  return [...filteredNodes].sort((a, b) => {
    const actA = a.isDisabledCategory ? 1 : 0;
    const actB = b.isDisabledCategory ? 1 : 0;
    if (actA !== actB) return actA - actB;
    
    if (searchQuery && hasNumericChar(searchQuery)) {
      const aDirect = isDirectPnOrSearchHelperMatch(a, searchQuery);
      const bDirect = isDirectPnOrSearchHelperMatch(b, searchQuery);
      if (aDirect && !bDirect) return -1;
      if (!aDirect && bDirect) return 1;
    }

    const pnA = a.part_number || '';
    const pnB = b.part_number || '';
    if (!pnA) return 1;
    if (!pnB) return -1;
    return pnA.localeCompare(pnB, undefined, { numeric: true });
  });
}
