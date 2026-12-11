import { canonicalStateName } from '../states.js';
import { loadDefaultView } from './data.js';
import { treeContainer } from './dom.js';
import { hasNumericChar, isDirectPnOrSearchHelperMatch, itemMatchesQuery as matchItemQuery } from './search.js';
import {
  autoExpandedNodes, categoryRules, currentViewMode, disabledCategories, disabledStates, filterHasChildren,
  filterHasParents, isDefaultMode, rawTree, searchMode, searchQuery, setFilteredTree,
  setFilterHasChildren, setFilterHasParents, setIsExplicitSearch, setSearchQuery, STATE_COLORS, topLevelBatch,
  topLevelOffset, topLevelTotal
} from './state.js';
import { renderFlatBomTable, renderTreeTable, sortTreeNodesRecursively } from './tree.js';
// Explorer filters: search mode, the filter drawer (categories, states, structure) and query matching.

export function applyStructuralFilter(nodes) {
  if (filterHasParents === null && filterHasChildren === null) return nodes;
  return nodes.filter(node => {
    if (filterHasParents !== null && Boolean(node.has_parents) !== filterHasParents) return false;
    if (filterHasChildren !== null && Boolean(node.has_children) !== filterHasChildren) return false;
    return true;
  });
}

export function renderBatchButton() {
  const activeTreeContainer = document.getElementById('tree-container') || treeContainer;
  if (!activeTreeContainer) return;
  // Remove existing batch button if any
  const old = document.getElementById('btn-fetch-next-batch');
  if (old) old.remove();
  if (currentViewMode !== 'nested' || !isDefaultMode || topLevelOffset >= topLevelTotal) return;

  const remaining = topLevelTotal - topLevelOffset;
  const btn = document.createElement('button');
  btn.id = 'btn-fetch-next-batch';
  btn.className = 'btn btn-secondary';
  btn.style.cssText = 'display:flex; align-items:center; gap:0.5rem; margin: 1rem auto; padding: 0.6rem 1.4rem;';
  btn.innerHTML = `<i class="fa-solid fa-chevron-down"></i> Load next ${Math.min(topLevelBatch, remaining)} of ${remaining} remaining`;
  btn.addEventListener('click', () => loadDefaultView(false));
  activeTreeContainer.appendChild(btn);
}

export function getSearchMode() { return searchMode; }

export function getFilterHasParents() { return filterHasParents; }

export function getFilterHasChildren() { return filterHasChildren; }

export function applyFilterAndRender() {
  if (currentViewMode === 'flat') {
    renderFlatBomTable();
    return;
  }
  autoExpandedNodes.clear();
  const result = [];
  
  rawTree.forEach(node => {
    const filtered = filterNode(node, searchQuery, String(node.id), []);
    if (filtered) {
      result.push(filtered);
    }
  });
  setFilteredTree(sortTreeNodesRecursively(applyStructuralFilter(result)));
  
  renderTreeTable();
}

export function compareItemsWithDirectMatchPriority(a, b, query) {
  if (query && hasNumericChar(query)) {
    const aDirect = isDirectPnOrSearchHelperMatch(a, query);
    const bDirect = isDirectPnOrSearchHelperMatch(b, query);
    if (aDirect && !bDirect) return -1;
    if (!aDirect && bDirect) return 1;
  }
  const pnA = a.part_number || a["Part Number"] || a.pn || '';
  const pnB = b.part_number || b["Part Number"] || b.pn || '';
  if (!pnA) return 1;
  if (!pnB) return -1;
  return pnA.localeCompare(pnB, undefined, { numeric: true });
}

export function itemMatchesQuery(item, query, mode = searchMode) {
  return matchItemQuery(item, query, mode || searchMode || 'all');
}

export function nodeMatchesQuery(node, query) {
  return itemMatchesQuery(node, query, searchMode);
}

export function filterNode(node, query, currentPath, parentPaths, ancestorMatched = false) {
  const categoryName = (node.pn_tag && node.pn_tag.name) || 'Unknown';
  const isDisabledCategory = disabledCategories.has(categoryName);
  const isDisabledState = disabledStates.has(node.state || 'Unknown');
  const isDisabled = isDisabledCategory || isDisabledState;

  const isSelfMatch = nodeMatchesQuery(node, query);
  const isMatch = isSelfMatch || ancestorMatched;
  const filteredChildren = [];

  if (node.children && node.children.length > 0) {
    node.children.forEach(child => {
      const childPath = `${currentPath}/${child.id}`;
      const filteredChild = filterNode(child, query, childPath, [...parentPaths, currentPath], isMatch);
      if (filteredChild) {
        filteredChildren.push(filteredChild);
      }
    });
  }

  const hasMatchingChildren = filteredChildren.length > 0;

  if (isMatch || hasMatchingChildren) {
    if (hasMatchingChildren && query && isSelfMatch) {
      parentPaths.forEach(p => autoExpandedNodes.add(p));
      autoExpandedNodes.add(currentPath);
    }
    return {
      ...node,
      children: filteredChildren,
      isMatch: isMatch,
      isDisabledCategory: isDisabled
    };
  }

  return null;
}

// Banner shown when the search found items that the category, state or
// structure filters hide (by default only DEFAULT_STATE_FILTER is shown).
export function renderHiddenMatchesNotice(count) {
  const box = document.createElement('div');
  box.className = 'search-hidden-notice';
  const text = document.createElement('span');
  text.textContent = `${count} more matching ${count === 1 ? 'part is' : 'parts are'} hidden by your filters.`;
  const btn = document.createElement('button');
  btn.className = 'btn btn-secondary';
  btn.id = 'btn-show-hidden-matches';
  btn.textContent = 'Show all';
  btn.addEventListener('click', () => {
    disabledCategories.clear();
    disabledStates.clear();
    setFilterHasParents(null);
    setFilterHasChildren(null);
    renderDrawerCategories();
    renderDrawerStates();
    renderDrawerStructural();
    renderFlatBomTable();
  });
  box.appendChild(text);
  box.appendChild(btn);
  return box;
}

export function renderDrawerCategories() {
  const container = document.getElementById('categories-filter-list');
  if (!container) return;
  container.innerHTML = '';
  
  const categoriesList = [];
  Object.entries(categoryRules).forEach(([prefix, rule]) => {
    if (rule.name) {
      categoriesList.push({
        prefix: prefix,
        name: rule.name,
        displayName: `${prefix} - ${rule.name}`,
        color: rule.color || '#8e9095'
      });
    }
  });
  
  // Add Unknown category
  categoriesList.push({
    prefix: '999',
    name: 'Unknown',
    displayName: 'Unknown',
    color: '#8e9095'
  });
  
  const sortedCategories = categoriesList.sort((a, b) => a.prefix.localeCompare(b.prefix, undefined, { numeric: true }));
  
  // Create Select All categories checkbox item
  const selectAllEl = document.createElement('div');
  selectAllEl.className = 'category-filter-item select-all-item';
  selectAllEl.style.fontWeight = '600';
  selectAllEl.style.borderBottom = '1px solid var(--card-border)';
  selectAllEl.style.paddingBottom = '0.5rem';
  selectAllEl.style.marginBottom = '0.5rem';
  
  const selectAllCheckbox = document.createElement('input');
  selectAllCheckbox.type = 'checkbox';
  selectAllCheckbox.className = 'category-filter-checkbox';
  selectAllCheckbox.checked = disabledCategories.size === 0;
  selectAllCheckbox.id = 'filter-cat-select-all';
  
  const selectAllLabel = document.createElement('label');
  selectAllLabel.className = 'category-filter-label';
  selectAllLabel.htmlFor = selectAllCheckbox.id;
  selectAllLabel.textContent = 'Select All';
  
  selectAllEl.appendChild(selectAllCheckbox);
  selectAllEl.appendChild(selectAllLabel);
  
  selectAllCheckbox.addEventListener('change', () => {
    if (selectAllCheckbox.checked) {
      disabledCategories.clear();
    } else {
      sortedCategories.forEach(cat => {
        disabledCategories.add(cat.name);
      });
    }
    renderDrawerCategories();
    applyFilterAndRender();
  });
  
  selectAllEl.addEventListener('click', (e) => {
    if (e.target !== selectAllCheckbox && e.target !== selectAllLabel && !selectAllLabel.contains(e.target)) {
      selectAllCheckbox.checked = !selectAllCheckbox.checked;
      selectAllCheckbox.dispatchEvent(new Event('change'));
    }
  });
  
  container.appendChild(selectAllEl);
  
  sortedCategories.forEach(({ name, displayName, color }) => {
    const isEnabled = !disabledCategories.has(name);
    
    const itemEl = document.createElement('div');
    itemEl.className = 'category-filter-item';
    
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.className = 'category-filter-checkbox';
    checkbox.checked = isEnabled;
    checkbox.id = `filter-cat-${name.replace(/\s+/g, '-')}`;
    
    const label = document.createElement('label');
    label.className = 'category-filter-label';
    label.htmlFor = checkbox.id;
    
    const colorDot = document.createElement('span');
    colorDot.className = 'category-color-dot';
    colorDot.style.backgroundColor = color;
    
    const nameText = document.createTextNode(displayName);
    
    label.appendChild(colorDot);
    label.appendChild(nameText);
    
    itemEl.appendChild(checkbox);
    itemEl.appendChild(label);
    
    checkbox.addEventListener('change', () => {
      if (checkbox.checked) {
        disabledCategories.delete(name);
      } else {
        disabledCategories.add(name);
      }
      updateFilterBadge();
      applyFilterAndRender();
    });
    
    itemEl.addEventListener('click', (e) => {
      if (e.target !== checkbox && e.target !== label && !label.contains(e.target)) {
        checkbox.checked = !checkbox.checked;
        checkbox.dispatchEvent(new Event('change'));
      }
    });
    
    container.appendChild(itemEl);
  });
  
  updateFilterBadge();
}

export function renderDrawerStates() {
  const container = document.getElementById('states-filter-list');
  if (!container) return;
  container.innerHTML = '';
  
  const states = Object.keys(STATE_COLORS);
  
  // Create Select All states checkbox item
  const selectAllEl = document.createElement('div');
  selectAllEl.className = 'category-filter-item select-all-item';
  selectAllEl.style.fontWeight = '600';
  selectAllEl.style.borderBottom = '1px solid var(--card-border)';
  selectAllEl.style.paddingBottom = '0.5rem';
  selectAllEl.style.marginBottom = '0.5rem';
  
  const selectAllCheckbox = document.createElement('input');
  selectAllCheckbox.type = 'checkbox';
  selectAllCheckbox.className = 'category-filter-checkbox';
  selectAllCheckbox.checked = disabledStates.size === 0;
  selectAllCheckbox.id = 'filter-state-select-all';
  
  const selectAllLabel = document.createElement('label');
  selectAllLabel.className = 'category-filter-label';
  selectAllLabel.htmlFor = selectAllCheckbox.id;
  selectAllLabel.textContent = 'Select All';
  
  selectAllEl.appendChild(selectAllCheckbox);
  selectAllEl.appendChild(selectAllLabel);
  
  selectAllCheckbox.addEventListener('change', () => {
    if (selectAllCheckbox.checked) {
      disabledStates.clear();
    } else {
      states.forEach(s => {
        disabledStates.add(s);
      });
    }
    renderDrawerStates();
    applyFilterAndRender();
  });
  
  selectAllEl.addEventListener('click', (e) => {
    if (e.target !== selectAllCheckbox && e.target !== selectAllLabel && !selectAllLabel.contains(e.target)) {
      selectAllCheckbox.checked = !selectAllCheckbox.checked;
      selectAllCheckbox.dispatchEvent(new Event('change'));
    }
  });
  
  container.appendChild(selectAllEl);
  
  states.forEach(stateName => {
    const isEnabled = !disabledStates.has(stateName);
    const color = STATE_COLORS[stateName];
    
    const itemEl = document.createElement('div');
    itemEl.className = 'category-filter-item';
    
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.className = 'category-filter-checkbox';
    checkbox.checked = isEnabled;
    checkbox.id = `filter-state-${stateName.replace(/\s+/g, '-')}`;
    
    const label = document.createElement('label');
    label.className = 'category-filter-label';
    label.htmlFor = checkbox.id;
    
    const colorDot = document.createElement('span');
    colorDot.className = 'category-color-dot';
    colorDot.style.backgroundColor = color;
    
    const nameText = document.createTextNode(canonicalStateName(stateName));
    
    label.appendChild(colorDot);
    label.appendChild(nameText);
    
    itemEl.appendChild(checkbox);
    itemEl.appendChild(label);
    
    checkbox.addEventListener('change', () => {
      if (checkbox.checked) {
        disabledStates.delete(stateName);
      } else {
        disabledStates.add(stateName);
      }
      updateFilterBadge();
      applyFilterAndRender();
    });
    
    itemEl.addEventListener('click', (e) => {
      if (e.target !== checkbox && e.target !== label && !label.contains(e.target)) {
        checkbox.checked = !checkbox.checked;
        checkbox.dispatchEvent(new Event('change'));
      }
    });
    
    container.appendChild(itemEl);
  });
  
  updateFilterBadge();
}

export function renderDrawerStructural() {
  const container = document.getElementById('structural-filter-list');
  if (!container) return;
  container.innerHTML = '';

  const options = [
    { label: 'Has Children', key: 'filterHasChildren', getter: () => filterHasChildren, setter: v => { setFilterHasChildren(v); } },
    { label: 'Has Parents',  key: 'filterHasParents',  getter: () => filterHasParents,  setter: v => { setFilterHasParents(v); } }
  ];

  options.forEach(({ label, getter, setter }) => {
    const wrapper = document.createElement('div');
    wrapper.className = 'structural-filter-item';
    wrapper.style.cssText = 'display:flex; align-items:center; gap:0.6rem; padding:0.35rem 0;';

    const labelEl = document.createElement('span');
    labelEl.className = 'category-filter-label';
    labelEl.style.minWidth = '9rem';
    labelEl.textContent = label + ':';

    const btnGroup = document.createElement('div');
    btnGroup.style.cssText = 'display:flex; gap:0.3rem;';

    const toggleStates = [
      { value: null,  text: 'Any' },
      { value: true,  text: 'Yes' },
      { value: false, text: 'No'  }
    ];

    function refresh() {
      const cur = getter();
      Array.from(btnGroup.children).forEach((btn, i) => {
        btn.classList.toggle('active', toggleStates[i].value === cur);
      });
    }

    toggleStates.forEach(({ value, text }) => {
      const btn = document.createElement('button');
      btn.className = 'btn btn-xs btn-secondary';
      btn.style.cssText = 'padding:0.2rem 0.55rem; font-size:0.75rem; border-radius:0.35rem;';
      btn.textContent = text;
      btn.addEventListener('click', () => {
        setter(value);
        refresh();
        updateFilterBadge();
        if (isDefaultMode) {
          setFilteredTree(applyStructuralFilter(rawTree));
          renderTreeTable();
          renderBatchButton();
        } else {
          applyFilterAndRender();
        }
      });
      btnGroup.appendChild(btn);
    });

    refresh();
    wrapper.appendChild(labelEl);
    wrapper.appendChild(btnGroup);
    container.appendChild(wrapper);
  });
}

export function updateFilterBadge() {
  const badge = document.getElementById('filter-badge');
  const btnFilterElement = document.getElementById('btn-filter');
  if (!badge || !btnFilterElement) return;
  
  const structuralCount = (filterHasParents !== null ? 1 : 0) + (filterHasChildren !== null ? 1 : 0);
  const count = disabledCategories.size + disabledStates.size + structuralCount;
  if (count > 0) {
    badge.textContent = count;
    badge.style.display = 'grid';
    btnFilterElement.classList.add('active-filter');
  } else {
    badge.style.display = 'none';
    btnFilterElement.classList.remove('active-filter');
  }
}

export function resetSearchState() {
  setSearchQuery('');
  setIsExplicitSearch(false);
}
