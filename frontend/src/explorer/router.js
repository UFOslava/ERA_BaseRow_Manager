import { refreshData } from './data.js';
import { bomExplorerView, itemDetailsView } from './dom.js';
import { hasUnsavedChanges, showItemPage, updateHeaderScrollState } from './item-page.js';
import { setCurrentItemId } from './state.js';
import { isPhoneMode, showPhoneExplorer } from '../phone/phone.js';
// Routing between the explorer and the item page (hash routes, back navigation).

export async function handleRouting() {
  const hash = window.location.hash;
  
  if (hash.startsWith('#/item/')) {
    const idStr = hash.replace('#/item/', '');
    const itemId = parseInt(idStr, 10);
    
    if (!isNaN(itemId)) {
      await showItemPage(itemId);
      return;
    }
  } else if (hash === '#/settings') {
    // Settings is its own page (settings.html); this hash route is left from before that.
    window.location.href = '/settings.html';
    return;
  }
  
  showExplorerPage();
}

export function handleBackNavigation() {
  if (hasUnsavedChanges()) {
    if (!confirm("You have unsaved changes. Discard them and return to BOM explorer?")) {
      return;
    }
  }
  window.location.hash = '';
}

export function showExplorerPage() {
  setCurrentItemId(null);
  if (itemDetailsView) itemDetailsView.style.display = 'none';
  if (bomExplorerView) bomExplorerView.style.display = 'block';
  document.title = 'ERA BOM Explorer';
  updateHeaderScrollState();
  // On a phone the explorer is the phone list; the desktop tree loads only on desktop.
  if (isPhoneMode()) showPhoneExplorer();
  else refreshData();
}

export function navigateToItem(itemId) {
  if (hasUnsavedChanges()) {
    if (!confirm("You have unsaved changes. Discard them and open item details?")) {
      return;
    }
  }
  window.location.hash = `#/item/${itemId}`;
}
