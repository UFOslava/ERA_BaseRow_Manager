import {
  checkGlobalAuthStatus, fetchBomTree, fetchFlatItems, fetchManufacturers, fetchRules, fetchScanStatus,
  fetchStates, fetchTopLevelItems, fetchUoMs
} from '../api.js';
import { statusIndicator, statusText, treeContainer } from './dom.js';
import {
  applyFilterAndRender, applyStructuralFilter, renderBatchButton, renderDrawerCategories, renderDrawerStates, renderDrawerStructural,
  updateFilterBadge
} from './filters.js';
import { populateManufacturersDropdown } from './item-page.js';
import {
  allItems, categoryRules, currentViewMode, DEFAULT_STATE_FILTER, disabledCategories, disabledStates,
  expandedNodes, filterHasChildren, filterHasParents, isDefaultMode, isExplicitSearch, isFlatItemsLoaded,
  manufacturers, rawTree, retryCountdownInterval, scanPollingInterval, searchQuery, setAllItems,
  setCategoryRules, setFilteredTree, setIsDefaultMode, setIsFlatItemsLoaded, setManufacturers, setRawTree,
  setRetryCountdownInterval, setScanPollingInterval, setTopLevelOffset, setTopLevelTotal, setUoms, STATE_COLORS,
  topLevelBatch, topLevelOffset, topLevelTotal, uoms
} from './state.js';
import {
  renderTreeTable, sortTreeNodesRecursively, updateChildrenSet, updateParentCounts, updateProblemsCountMap
} from './tree.js';
import { showLoadingToast, showToast } from './ui.js';
// Data loading: backend health, the default view, refresh and polling, lookup tables.

export async function checkBackendHealth() {
  try {
    const authState = await checkGlobalAuthStatus();
    if (authState.isComplete) {
      if (statusIndicator) statusIndicator.className = 'status-indicator healthy';
      if (statusText) statusText.textContent = 'Baserow Online';
    }
  } catch (error) {
    if (statusIndicator) statusIndicator.className = 'status-indicator error';
    if (statusText) statusText.textContent = 'Baserow Offline';
  }
}

export async function loadDefaultView(reset = false) {
  if (currentViewMode === 'flat') {
    setIsDefaultMode(false);
    await refreshData();
    return;
  }
  if (reset) {
    setTopLevelOffset(0);
    setTopLevelTotal(0);
    setRawTree([]);
    setFilteredTree([]);
  }

  const activeTreeContainer = document.getElementById('tree-container') || treeContainer;

  // Check authentication completeness before attempting queries
  const authState = await checkGlobalAuthStatus();
  if (!authState.isComplete) {
    if (activeTreeContainer) {
      activeTreeContainer.innerHTML = `
        <div class="auth-empty-state">
          <i class="fa-solid fa-triangle-exclamation main-icon"></i>
          <h2>Baserow Authentication Incomplete</h2>
          <p>Baserow API Token or database table IDs are missing or unverified. Please configure your Baserow connection in Settings to load BOM data.</p>
          <a href="/settings.html#auth" class="btn btn-primary"><i class="fa-solid fa-key"></i> Configure Authentication</a>
        </div>
      `;
    }
    return;
  }

  const loadingToast = reset ? showLoadingToast('Loading production items...', 15) : null;

  try {
    // Ensure rules + states are loaded for the drawer
    if (Object.keys(categoryRules).length === 0) {
      const [rulesData, statesData, uomsData] = await Promise.all([
        fetchRules().catch(() => ({})),
        fetchStates().catch(() => null),
        fetchUoMs().catch(() => [])
      ]);
      setCategoryRules(rulesData || {});
      setUoms(uomsData || []);
      if (statesData && Object.keys(statesData).length > 0) {
        Object.keys(STATE_COLORS).forEach(k => delete STATE_COLORS[k]);
        Object.entries(statesData).forEach(([name, info]) => {
          STATE_COLORS[name] = info.color || '#8e9095';
        });
        // Sync disabledStates to match default filter (all except DEFAULT_STATE_FILTER)
        disabledStates.clear();
        Object.keys(STATE_COLORS).forEach(name => {
          if (name !== DEFAULT_STATE_FILTER) disabledStates.add(name);
        });
      } else {
        // Fallback — disable all states except the default
        disabledStates.clear();
        Object.keys(STATE_COLORS).forEach(name => {
          if (name !== DEFAULT_STATE_FILTER) disabledStates.add(name);
        });
      }
    }

    renderDrawerCategories();
    renderDrawerStates();
    renderDrawerStructural();
    updateFilterBadge();

    const data = await fetchTopLevelItems(DEFAULT_STATE_FILTER, topLevelOffset, topLevelBatch);
    setTopLevelTotal(data.total || 0);
    const newNodes = (data.items || []).map(item => ({
      ...item,
      revision: item.revision || item["Revision"] || '',
      quantity_label: 'Root',
      pcb_symbol: 'N/A',
      children: []
    }));

    // Append the new batch to rawTree
    setRawTree([...rawTree, ...newNodes]);
    setFilteredTree(applyStructuralFilter(rawTree));
    setTopLevelOffset(topLevelOffset + (newNodes.length));

    renderTreeTable();
    renderBatchButton();
    if (loadingToast) loadingToast.complete(`Loaded ${topLevelTotal} production items.`);
  } catch (err) {
    if (loadingToast) loadingToast.dismiss();
    showToast(err.message, 'error');
    if (activeTreeContainer && reset) {
      activeTreeContainer.innerHTML = `<div class="loading-spinner" style="color:var(--color-danger)">Failed to load items. <button id="btn-retry-refresh" class="btn btn-secondary" style="margin-left:0.5rem">Retry</button></div>`;
      const retryBtn = document.getElementById('btn-retry-refresh');
      if (retryBtn) retryBtn.addEventListener('click', () => loadDefaultView(true));
    }
  }
}

export async function refreshData() {
  if (retryCountdownInterval) {
    clearInterval(retryCountdownInterval);
    setRetryCountdownInterval(null);
  }

  const isFilterActive = disabledCategories.size > 0 || disabledStates.size > 0;
  const isSearchActive = searchQuery.length >= 4 || isExplicitSearch;

  // Default mode: only the DEFAULT_STATE_FILTER state is active (no category filter, no search)
  const isOnlyDefaultStateActive = disabledCategories.size === 0 &&
    disabledStates.size === Object.keys(STATE_COLORS).length - 1 &&
    !disabledStates.has(DEFAULT_STATE_FILTER) &&
    !isSearchActive;

  if (currentViewMode === 'nested') {
    if (!isFilterActive && !isSearchActive) {
      // No filter at all — switch to default mode and load first batch
      setIsDefaultMode(true);
      await loadDefaultView(true);
      return;
    }

    if (isOnlyDefaultStateActive && filterHasParents === null && filterHasChildren === null) {
      // Pure default mode — use paginated top-level endpoint
      setIsDefaultMode(true);
      await loadDefaultView(true);
      return;
    }
  }

  // Flat BOM mode OR any custom active filter/search in nested mode — use full tree
  setIsDefaultMode(false);

  const loadingToast = showLoadingToast('Loading BOM data from Baserow...', 20);
  const activeTreeContainer = document.getElementById('tree-container') || treeContainer;
  try {
    const spinner = activeTreeContainer ? activeTreeContainer.querySelector('.loading-spinner') : null;
    if (!spinner && activeTreeContainer) {
      activeTreeContainer.innerHTML = '<div class="loading-spinner">Loading BOM data from Baserow...</div>';
    }
    
    const [treeData, rulesData, flatData, statesData, uomsData] = await Promise.all([
      fetchBomTree(),
      fetchRules().catch(err => {
        console.error("Failed to fetch rules", err);
        return {};
      }),
      fetchFlatItems().catch(err => {
        console.error("Failed to fetch flat items", err);
        return [];
      }),
      fetchStates().catch(err => {
        console.error("Failed to fetch states", err);
        return null;
      }),
      fetchUoMs().catch(err => {
        console.error("Failed to fetch UoMs", err);
        return [];
      })
    ]);
    setUoms(uomsData || []);

    if (loadingToast) loadingToast.updateProgress(75, 'Rendering BOM tree...');

    setAllItems(flatData || []);
    setIsFlatItemsLoaded(true);
    setCategoryRules(rulesData || {});
    if (statesData && Object.keys(statesData).length > 0) {
      Object.keys(STATE_COLORS).forEach(k => delete STATE_COLORS[k]);
      Object.entries(statesData).forEach(([name, info]) => {
        STATE_COLORS[name] = info.color || "#8e9095";
      });
    }
    
    setRawTree(sortTreeNodesRecursively(treeData));
    updateProblemsCountMap(rawTree);
    updateParentCounts(rawTree);
    updateChildrenSet(rawTree);
    
    if (expandedNodes.size === 0) {
      rawTree.forEach(node => {
        expandedNodes.add(String(node.id));
      });
    }
    
    renderDrawerCategories();
    renderDrawerStates();
    renderDrawerStructural();
    applyFilterAndRender();
    startPollingIfScanning();

    if (loadingToast) loadingToast.complete('BOM data loaded.');
  } catch (error) {
    if (loadingToast) loadingToast.dismiss();
    showToast(error.message, 'error');
    if (activeTreeContainer) {
      activeTreeContainer.innerHTML = `
        <div class="loading-spinner" style="color: var(--color-danger); display: flex; flex-direction: column; align-items: center; gap: 1rem;">
          <div>Error: failed to fetch BOM tree</div>
          <button id="btn-retry-refresh" class="btn btn-secondary" style="margin-top: 0.5rem; display: inline-flex; align-items: center; gap: 0.5rem;">
            <i class="fa-solid fa-arrows-rotate"></i>
            <span>Refresh (10s)</span>
          </button>
        </div>
      `;
      
      const retryBtn = document.getElementById('btn-retry-refresh');
      if (retryBtn) {
        let count = 10;
        const btnText = retryBtn.querySelector('span');
        
        setRetryCountdownInterval(setInterval(() => {
          count--;
          if (count <= 0) {
            clearInterval(retryCountdownInterval);
            setRetryCountdownInterval(null);
            refreshData();
          } else {
            if (btnText) btnText.textContent = `Refresh (${count}s)`;
          }
        }, 1000));
        
        retryBtn.addEventListener('click', () => {
          if (retryCountdownInterval) {
            clearInterval(retryCountdownInterval);
            setRetryCountdownInterval(null);
          }
          refreshData();
        });
      }
    }
  }
}

export async function startPollingIfScanning() {
  if (scanPollingInterval) return;
  
  try {
    const statusObj = await fetchScanStatus();
    if (statusObj && (statusObj.status === 'running' || statusObj.status === 'pending')) {
      setScanPollingInterval(setInterval(async () => {
        const checkStatus = await fetchScanStatus();
        if (checkStatus.status === 'completed' || checkStatus.status === 'failed') {
          clearInterval(scanPollingInterval);
          setScanPollingInterval(null);
          refreshDataSilent();
        }
      }, 3000));
    }
  } catch (err) {
    console.error('Error starting scanner polling:', err);
  }
}

export async function refreshDataSilent() {
  if (isDefaultMode && currentViewMode === 'nested') {
    // Re-run default view silently (reload from scratch)
    await loadDefaultView(true);
    return;
  }
  const isFilterActive = disabledCategories.size > 0 || disabledStates.size > 0;
  const isSearchActive = searchQuery.length >= 4 || isExplicitSearch;
  if (!isFilterActive && !isSearchActive && currentViewMode === 'nested') {
    return;
  }
  try {
    const [treeData, rulesData, flatData, statesData, uomsData] = await Promise.all([
      fetchBomTree(),
      fetchRules().catch(err => {
        console.error("Failed to fetch rules", err);
        return {};
      }),
      fetchFlatItems().catch(err => {
        console.error("Failed to fetch flat items", err);
        return [];
      }),
      fetchStates().catch(err => {
        console.error("Failed to fetch states", err);
        return null;
      }),
      fetchUoMs().catch(err => {
        console.error("Failed to fetch UoMs", err);
        return [];
      })
    ]);
    setUoms(uomsData || []);
    setAllItems(flatData || []);
    setIsFlatItemsLoaded(true);
    setCategoryRules(rulesData || {});
    if (statesData && Object.keys(statesData).length > 0) {
      Object.keys(STATE_COLORS).forEach(k => delete STATE_COLORS[k]);
      Object.entries(statesData).forEach(([name, info]) => {
        STATE_COLORS[name] = info.color || "#8e9095";
      });
    }
    setRawTree(sortTreeNodesRecursively(treeData));
    updateProblemsCountMap(rawTree);
    updateParentCounts(rawTree);
    updateChildrenSet(rawTree);
    renderDrawerCategories();
    renderDrawerStates();
    renderDrawerStructural();
    applyFilterAndRender();
  } catch (err) {
    console.error('Silent refresh failed:', err);
  }
}

export async function ensureManufacturersLoaded() {
  if (manufacturers.length > 0) return;
  try {
    setManufacturers(await fetchManufacturers());
    populateManufacturersDropdown();
  } catch (err) {
    console.error("Failed to load manufacturers:", err);
  }
}

export async function ensureUoMsLoaded() {
  if (uoms && uoms.length > 0) return;
  try {
    const data = await fetchUoMs();
    setUoms(data || []);
  } catch (err) {
    console.error("Failed to load UoMs:", err);
  }
}

export async function ensureAllItemsLoaded(force = false) {
  if (isFlatItemsLoaded && !force && allItems.length > 1) return;
  try {
    const data = await fetchFlatItems();
    if (data && Array.isArray(data)) {
      const existingMap = new Map((allItems || []).map(i => [i.id, i]));
      data.forEach(item => existingMap.set(item.id, item));
      setAllItems(Array.from(existingMap.values()));
      setIsFlatItemsLoaded(true);
    }
  } catch (err) {
    console.error("Failed to load all items:", err);
  }
}

export async function ensureRulesLoaded() {
  if (Object.keys(categoryRules).length > 0) return;
  try {
    const rules = await fetchRules();
    setCategoryRules(rules || {});
  } catch (err) {
    console.error("Failed to load category rules:", err);
  }
}
