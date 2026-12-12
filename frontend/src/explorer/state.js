// Shared state of the BOM explorer page (index.html).
// Other modules read these as live imports and change them only through the setters below,
// because an ES module import cannot be reassigned by the importing module.

// --- Tree and search ---
export let rawTree = [];
export let filteredTree = [];
export let searchQuery = '';
export let isExplicitSearch = false;
export let searchMode = 'all'; // 'all' = every token must match, 'any' = at least one token must match
export let expandedNodes = new Set();
export let autoExpandedNodes = new Set();
export let retryCountdownInterval = null;
export let isBusy = false;

// --- Item page ---
export let currentParentItemDetails = null;
export let currentItemId = null;
export let currentItem = null;
export let originalData = {
  description: '',
  source: '',
  externalPn: '',
  state: 'Unknown',
  manufacturerId: '',
  price: null,
  lotSize: 1,
  unitPrice: null,
  purchaseUoM: '',
  consumptionUoM: '',
  sourcedBy: 'TBD',
  notes: '',
  blackbox: false,
  purchaseKit: false,
  datasheets: [],
  images: []
};
export let currentDatasheets = [];
export let currentImages = [];
export let currentGalleryIndex = 0;
export let allItems = [];
export let isFlatItemsLoaded = false;
export let uoms = [];
export let manufacturers = [];

// --- Work instructions ---
export let currentInstructionParentId = null;
export let currentInstructionSetIndex = 1;
export let currentInstructionSteps = [];
export let currentInstructionComparison = [];
export let editingStepId = null;
export let stepPhotoUpload = [];
export let insertStepAtIndex = null;
export let currentActionItems = [];
export let currentToolSlots = [];

// --- Filters, default view and counts ---
export let scanPollingInterval = null;
export let categoryRules = {};
export let disabledCategories = new Set();
export let disabledStates = new Set();
export let STATE_COLORS = {
  "Released": "#00FF00",
  "Development": "hsl(210, 75%, 50%)",
  "Superseded": "hsl(38, 95%, 50%)",
  "EOL": "hsl(25, 75%, 45%)",
  "Obsolete": "hsl(355, 80%, 50%)",
  "Unknown": "hsl(0, 0%, 60%)",
  // Legacy (pre-QI-001) names, still rows in the states table
  "Production Use": "#00FF00",
  "Engineering Use": "hsl(210, 75%, 50%)",
  "Finish Stock (Use Up)": "hsl(38, 95%, 50%)",
  "Do Not Use (Discard)": "hsl(355, 80%, 50%)"
};
// QI-001: nothing is Released yet (D-10 open), so the default view shows Development items.
export const DEFAULT_STATE_FILTER = 'Development';
export let isDefaultMode = true;  // true = showing the default paginated view
export let topLevelOffset = 0;
export let topLevelTotal = 0;
export let topLevelBatch = 50;
export let filterHasParents = null;  // null=any, true=must have parents, false=must NOT have parents
export let filterHasChildren = null; // null=any, true=must have children, false=must NOT have children
export let currentViewMode = 'nested'; // 'nested' or 'flat'
export let parentCountsMap = new Map(); // itemId -> Set of parentIds
export let itemHasChildrenSet = new Set(); // itemId
export let problemsCountMap = new Map(); // itemId -> problems_count
export let tbdMap = new Map(); // itemId -> { price, manufacturer } (TBD flags from the tree)

// --- Setters ---
export function setRawTree(value) { rawTree = value; }
export function setFilteredTree(value) { filteredTree = value; }
export function setSearchQuery(value) { searchQuery = value; }
export function setIsExplicitSearch(value) { isExplicitSearch = value; }
export function setSearchMode(value) { searchMode = value; }
export function setExpandedNodes(value) { expandedNodes = value; }
export function setAutoExpandedNodes(value) { autoExpandedNodes = value; }
export function setRetryCountdownInterval(value) { retryCountdownInterval = value; }
export function setIsBusy(value) { isBusy = value; }
export function setCurrentParentItemDetails(value) { currentParentItemDetails = value; }
export function setCurrentItemId(value) { currentItemId = value; }
export function setCurrentItem(value) { currentItem = value; }
export function setOriginalData(value) { originalData = value; }
export function setCurrentDatasheets(value) { currentDatasheets = value; }
export function setCurrentImages(value) { currentImages = value; }
export function setCurrentGalleryIndex(value) { currentGalleryIndex = value; }
export function setAllItems(value) { allItems = value; }
export function setIsFlatItemsLoaded(value) { isFlatItemsLoaded = !!value; }
export function setUoms(value) { uoms = value; }
export function setManufacturers(value) { manufacturers = value; }
export function setCurrentInstructionParentId(value) { currentInstructionParentId = value; }
export function setCurrentInstructionSetIndex(value) { currentInstructionSetIndex = value; }
export function setCurrentInstructionSteps(value) { currentInstructionSteps = value; }
export function setCurrentInstructionComparison(value) { currentInstructionComparison = value; }
export function setEditingStepId(value) { editingStepId = value; }
export function setStepPhotoUpload(value) { stepPhotoUpload = value; }
export function setInsertStepAtIndex(value) { insertStepAtIndex = value; }
export function setCurrentActionItems(value) { currentActionItems = value; }
export function setCurrentToolSlots(value) { currentToolSlots = value; }
export function setScanPollingInterval(value) { scanPollingInterval = value; }
export function setCategoryRules(value) { categoryRules = value; }
export function setDisabledCategories(value) { disabledCategories = value; }
export function setDisabledStates(value) { disabledStates = value; }
export function setSTATE_COLORS(value) { STATE_COLORS = value; }
export function setIsDefaultMode(value) { isDefaultMode = value; }
export function setTopLevelOffset(value) { topLevelOffset = value; }
export function setTopLevelTotal(value) { topLevelTotal = value; }
export function setTopLevelBatch(value) { topLevelBatch = value; }
export function setFilterHasParents(value) { filterHasParents = value; }
export function setFilterHasChildren(value) { filterHasChildren = value; }
export function setCurrentViewMode(value) { currentViewMode = value; }
export function setParentCountsMap(value) { parentCountsMap = value; }
export function setItemHasChildrenSet(value) { itemHasChildrenSet = value; }
export function setProblemsCountMap(value) { problemsCountMap = value; }
