import { escapeHtml } from './escape.js';
import { initProductionTargetsSettings, loadProductionTargetsSettings } from './production-targets-settings.js';
import {
  fetchRules, saveRules, getHealth, fetchLogsConfig,
  saveLogsConfig, fetchActiveLog, fetchQuickActionTemplates, saveQuickActionTemplates,
  fetchWiTemplates, uploadWiTemplate, replaceWiTemplate, deleteWiTemplate,
  fetchWiConfig, saveWiConfig, approveWiTemplate,
  fetchAuthStatus, fetchAuthConfig, testAuthConfig, saveAuthConfig, checkGlobalAuthStatus,
  fetchBackupsList, createBackup, restoreBackup, deleteBackup, fetchBackupConfig, saveBackupConfig
} from './api.js';

let originalRules = null;
let currentRules = null;
let originalTemplates = null;
let currentTemplates = null;
let originalAuthConfig = null;
let currentAuthConfig = null;
let activeSettingsTab = 'auth';
let activeTestTemplateIndex = 0;

let btnSettingsBack = null;
let btnSettingsRevert = null;
let btnSettingsSave = null;
let rulesEditorContainer = null;
let btnAddRule = null;
let statusIndicator = null;
let statusText = null;

async function init() {
  btnSettingsBack = document.getElementById('btn-settings-back');
  btnSettingsRevert = document.getElementById('btn-settings-revert');
  btnSettingsSave = document.getElementById('btn-save-settings') || document.getElementById('btn-settings-save');
  rulesEditorContainer = document.getElementById('rules-editor-container');
  btnAddRule = document.getElementById('btn-add-rule');
  initProductionTargetsSettings(showToast);
  statusIndicator = document.getElementById('status-indicator');
  statusText = document.getElementById('status-text');

  checkBackendHealth();
  checkGlobalAuthStatus();
  initAuthTab();
  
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
    
    const menuItemSettings = document.getElementById('menu-item-settings');
    if (menuItemSettings) {
      menuItemSettings.addEventListener('click', (e) => {
        e.preventDefault();
        hamburgerMenu.classList.remove('open');
      });
    }
  }
  
  if (btnSettingsBack) {
    btnSettingsBack.addEventListener('click', () => {
      if (hasUnsavedSettingsChanges()) {
        if (!confirm("You have unsaved settings. Discard them and return to BOM explorer?")) {
          return;
        }
      }
      window.location.href = '/';
    });
  }
  if (btnSettingsRevert) btnSettingsRevert.addEventListener('click', revertSettings);
  if (btnSettingsSave) btnSettingsSave.addEventListener('click', saveSettingsChanges);
  
  if (btnAddRule) btnAddRule.addEventListener('click', addNewRuleRow);
  // Sidebar tabs switcher
  const tabItems = document.querySelectorAll('.settings-tabs .tab-item');
  tabItems.forEach(tab => {
    tab.addEventListener('click', () => {
      tabItems.forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      
      const tabName = tab.getAttribute('data-tab');
      activeSettingsTab = tabName;
      
      document.querySelectorAll('.tab-content').forEach(content => {
        content.style.display = 'none';
      });
      const selectedContent = document.getElementById(`tab-${tabName}`);
      if (selectedContent) selectedContent.style.display = 'block';
      
      if (tabName === 'logs') {
        if (window._loadLogsConfig) window._loadLogsConfig();
      }

      if (tabName === 'templates') {
        renderTemplatesEditor();
        updateTestPreview();
      }

      if (tabName === 'auth') {
        loadAuthConfig();
      }

      if (tabName === 'production') {
        loadProductionTargetsSettings();
      }
    });
  });

  // Default tab or hash selection
  let defaultTab = 'auth';
  if (window.location.hash) {
    const hash = window.location.hash.replace('#', '');
    if (document.getElementById(`tab-${hash}`)) {
      defaultTab = hash;
    }
  }
  const defaultTabEl = document.querySelector(`.settings-tabs .tab-item[data-tab="${defaultTab}"]`);
  if (defaultTabEl) {
    defaultTabEl.click();
  }

  window.addEventListener('beforeunload', (e) => {
    if (hasUnsavedSettingsChanges()) {
      e.preventDefault();
      e.returnValue = 'You have unsaved changes. Are you sure you want to leave?';
      return e.returnValue;
    }
  });

  initLogsTab();
  
  ['test-input-action', 'test-input-a1', 'test-input-a2', 'test-input-a3', 'test-input-t1', 'test-input-t2'].forEach(id => {
    const input = document.getElementById(id);
    if (input) {
      input.addEventListener('input', updateTestPreview);
      input.addEventListener('change', updateTestPreview);
    }
  });

  const btnAddTemplate = document.getElementById('btn-add-template');
  if (btnAddTemplate) {
    btnAddTemplate.addEventListener('click', () => {
      currentTemplates.push({ action: 'New Action', template: '{action} {a.1} onto {a.2}' });
      activeTestTemplateIndex = currentTemplates.length - 1;
      renderTemplatesEditor();
      checkSettingsChanges();
      updateTestPreview();
    });
  }

  // WI Templates setup
  const btnUploadWi = document.getElementById('btn-upload-wi-template');
  if (btnUploadWi) btnUploadWi.addEventListener('click', handleUploadWiTemplate);
  const btnSaveWiConfig = document.getElementById('btn-save-wi-config');
  if (btnSaveWiConfig) btnSaveWiConfig.addEventListener('click', handleSaveWiConfig);

  await loadSettingsData();

  setInterval(checkBackendHealth, 15000);
}

async function checkBackendHealth() {
  try {
    await getHealth();
    if (statusIndicator) {
      statusIndicator.className = 'status-indicator healthy';
    }
    if (statusText) statusText.textContent = 'API Connected';
  } catch (err) {
    if (statusIndicator) {
      statusIndicator.className = 'status-indicator error';
    }
    if (statusText) statusText.textContent = 'API Offline';
  }
}

async function loadSettingsData() {
  if (rulesEditorContainer) rulesEditorContainer.innerHTML = '<div class="loading-spinner">Loading settings...</div>';
  
  try {
    const rules = await fetchRules();
    const templates = await fetchQuickActionTemplates();
    
    originalRules = rules;
    currentRules = Object.keys(rules).map(k => ({ prefix: k, name: rules[k].name, color: rules[k].color }));
    
    originalTemplates = templates;
    currentTemplates = JSON.parse(JSON.stringify(templates));
    
    renderRulesEditor();
    renderTemplatesEditor();
    updateTestPreview();
    checkSettingsChanges();
    
    // WI Templates & Config
    await loadWiTemplates();
    await loadWiConfig();
  } catch (err) {
    showToast(`Error loading settings: ${err.message}`, 'error');
  }
}

function renderRulesEditor() {
  if (!rulesEditorContainer) return;
  rulesEditorContainer.innerHTML = '';
  
  currentRules.forEach((rule, idx) => {
    const row = document.createElement('div');
    row.className = 'prefix-rule-row';
    
    const prefixInput = document.createElement('input');
    prefixInput.type = 'text';
    prefixInput.className = 'form-input';
    prefixInput.value = rule.prefix;
    prefixInput.placeholder = 'Prefix...';
    prefixInput.addEventListener('input', (e) => {
      rule.prefix = e.target.value.trim();
      checkSettingsChanges();
    });
    
    // Live Preview Badge
    const previewSpan = document.createElement('span');
    previewSpan.className = 'pn-tag-badge';
    previewSpan.style.textAlign = 'center';
    previewSpan.style.display = 'inline-block';
    
    const updatePreview = () => {
      previewSpan.textContent = rule.name || 'Preview';
      previewSpan.style.borderColor = rule.color || '#ffffff';
      previewSpan.style.color = rule.color || '#ffffff';
      previewSpan.style.backgroundColor = `${rule.color || '#ffffff'}15`;
    };
    updatePreview();
    
    const nameInput = document.createElement('input');
    nameInput.type = 'text';
    nameInput.className = 'form-input';
    nameInput.value = rule.name;
    nameInput.placeholder = 'Category Name...';
    nameInput.addEventListener('input', (e) => {
      rule.name = e.target.value;
      updatePreview();
      checkSettingsChanges();
    });
    
    const colorWrapper = document.createElement('div');
    colorWrapper.className = 'color-input-wrapper';
    
    const picker = document.createElement('input');
    picker.type = 'color';
    picker.className = 'color-picker';
    picker.value = rule.color || '#ffffff';
    
    const colorText = document.createElement('input');
    colorText.type = 'text';
    colorText.className = 'form-input color-text';
    colorText.value = rule.color || '#ffffff';
    colorText.placeholder = '#ffffff';
    
    picker.addEventListener('input', (e) => {
      colorText.value = e.target.value;
      rule.color = e.target.value;
      updatePreview();
      checkSettingsChanges();
    });
    colorText.addEventListener('input', (e) => {
      picker.value = e.target.value;
      rule.color = e.target.value;
      updatePreview();
      checkSettingsChanges();
    });
    
    colorWrapper.appendChild(picker);
    colorWrapper.appendChild(colorText);
    
    const delBtn = document.createElement('button');
    delBtn.className = 'btn btn-secondary btn-delete-cond-btn';
    delBtn.innerHTML = '<i class="fa-solid fa-trash"></i>';
    delBtn.addEventListener('click', () => {
      currentRules.splice(idx, 1);
      renderRulesEditor();
      checkSettingsChanges();
    });
    
    row.appendChild(prefixInput);
    row.appendChild(nameInput);
    row.appendChild(colorWrapper);
    row.appendChild(previewSpan);
    row.appendChild(delBtn);
    
    rulesEditorContainer.appendChild(row);
  });
}

function isAuthChanged() {
  if (!originalAuthConfig) return false;
  const hostVal = (document.getElementById('auth-input-host')?.value || '').trim();
  const portVal = (document.getElementById('auth-input-port')?.value || '').trim();
  const tokenVal = (document.getElementById('auth-input-token')?.value || '').trim();
  const emailVal = (document.getElementById('auth-input-email')?.value || '').trim();
  const pwVal = (document.getElementById('auth-input-password')?.value || '').trim();
  const dbIdVal = (document.getElementById('auth-input-db-id')?.value || '').trim();

  const origHost = (originalAuthConfig.host || '').trim();
  const origPort = (originalAuthConfig.port || '').trim();
  const origToken = (originalAuthConfig.token_preview || originalAuthConfig.token || '').trim();
  const origEmail = (originalAuthConfig.admin_email_preview || originalAuthConfig.admin_email || '').trim();
  const origPw = (originalAuthConfig.admin_password_preview || originalAuthConfig.admin_password || '').trim();
  const origDbId = (originalAuthConfig.database_id ? String(originalAuthConfig.database_id) : '').trim();

  if (hostVal !== origHost) return true;
  if (portVal !== origPort) return true;
  if (tokenVal !== origToken && !tokenVal.includes('•')) return true;
  if (emailVal !== origEmail && !emailVal.includes('•')) return true;
  if (pwVal !== origPw && !pwVal.includes('•')) return true;
  if (dbIdVal !== origDbId) return true;

  return false;
}

function hasUnsavedSettingsChanges() {
  let rulesChanged = false;
  let templatesChanged = false;

  if (currentRules && originalRules) {
    const dictRules = {};
    currentRules.forEach(r => {
      if (r.prefix.trim()) {
        dictRules[r.prefix.trim()] = { name: r.name, color: r.color };
      }
    });
    rulesChanged = JSON.stringify(originalRules) !== JSON.stringify(dictRules);
  }

  if (currentTemplates && originalTemplates) {
    templatesChanged = JSON.stringify(originalTemplates) !== JSON.stringify(currentTemplates);
  }

  const authChanged = isAuthChanged();

  return rulesChanged || templatesChanged || authChanged;
}

function checkSettingsChanges() {
  const changed = hasUnsavedSettingsChanges();
  if (btnSettingsSave) btnSettingsSave.disabled = !changed;
  if (btnSettingsRevert) btnSettingsRevert.disabled = !changed;
}

function revertSettings() {
  if (originalAuthConfig) {
    const hostInput = document.getElementById('auth-input-host');
    const portInput = document.getElementById('auth-input-port');
    const tokenInput = document.getElementById('auth-input-token');
    const emailInput = document.getElementById('auth-input-email');
    const pwInput = document.getElementById('auth-input-password');
    const dbIdInput = document.getElementById('auth-input-db-id');

    if (hostInput && originalAuthConfig.host !== undefined) hostInput.value = originalAuthConfig.host;
    if (portInput) portInput.value = originalAuthConfig.port || '';
    if (tokenInput) {
      if (originalAuthConfig.has_token && originalAuthConfig.token_preview) {
        tokenInput.value = originalAuthConfig.token_preview;
      } else if (originalAuthConfig.token !== undefined) {
        tokenInput.value = originalAuthConfig.token;
      }
    }
    if (emailInput) {
      if (originalAuthConfig.has_admin_email && originalAuthConfig.admin_email_preview) {
        emailInput.value = originalAuthConfig.admin_email_preview;
      } else if (originalAuthConfig.admin_email) {
        emailInput.value = originalAuthConfig.admin_email;
      }
    }
    if (pwInput) {
      if (originalAuthConfig.has_admin_password && originalAuthConfig.admin_password_preview) {
        pwInput.value = originalAuthConfig.admin_password_preview;
      } else if (originalAuthConfig.admin_password) {
        pwInput.value = originalAuthConfig.admin_password;
      }
    }
    if (dbIdInput) dbIdInput.value = originalAuthConfig.database_id || '';

    updateAuthStatusUI(originalAuthConfig);
    renderAuthTables(originalAuthConfig.tables);
  }

  if (originalRules) {
    currentRules = Object.keys(originalRules).map(k => ({ prefix: k, name: originalRules[k].name, color: originalRules[k].color }));
    renderRulesEditor();
  }
  if (originalTemplates) {
    currentTemplates = JSON.parse(JSON.stringify(originalTemplates));
    renderTemplatesEditor();
    updateTestPreview();
  }

  activeTestTemplateIndex = 0;

  checkSettingsChanges();
  showToast('Settings reverted to saved state', 'success');
}

async function saveSettingsChanges() {
  const authChanged = isAuthChanged();
  const rulesChanged = currentRules && originalRules && (JSON.stringify(originalRules) !== JSON.stringify(
    currentRules.reduce((acc, r) => {
      if (r.prefix.trim()) acc[r.prefix.trim()] = { name: r.name, color: r.color };
      return acc;
    }, {})
  ));
  const templatesChanged = currentTemplates && originalTemplates && (JSON.stringify(originalTemplates) !== JSON.stringify(currentTemplates));

  if (!authChanged && !rulesChanged && !templatesChanged && activeSettingsTab !== 'auth') return;

  if (currentRules && rulesChanged) {
    const invalidRule = currentRules.find(r => !r.prefix.trim() || !r.name.trim());
    if (invalidRule) {
      showToast('Category rules must have a valid prefix and name.', 'error');
      return;
    }
  }

  if (currentTemplates && templatesChanged) {
    const invalidTemplate = currentTemplates.find(t => !t.action.trim() || !t.template.trim());
    if (invalidTemplate) {
      showToast('Templates must have a valid action name and template pattern.', 'error');
      return;
    }
  }

  try {
    if (btnSettingsSave) btnSettingsSave.disabled = true;

    if (authChanged || activeSettingsTab === 'auth') {
      await handleSaveAuth();
    }

    if (currentRules && rulesChanged) {
      const dictRules = {};
      currentRules.forEach(r => {
        if (r.prefix.trim()) dictRules[r.prefix.trim()] = { name: r.name, color: r.color };
      });
      await saveRules(dictRules);
      originalRules = dictRules;
    }

    if (currentTemplates && templatesChanged) {
      await saveQuickActionTemplates(currentTemplates);
      originalTemplates = JSON.parse(JSON.stringify(currentTemplates));
    }

    checkSettingsChanges();
    showToast('Settings saved successfully.', 'success');
  } catch (err) {
    showToast(`Error saving settings: ${err.message}`, 'error');
    if (btnSettingsSave) btnSettingsSave.disabled = false;
  }
}

function addNewRuleRow() {
  currentRules.push({ prefix: '', name: '', color: '#ffffff' });
  renderRulesEditor();
  checkSettingsChanges();
}

function showToast(message, type = 'success', progress = null) {
  const toastContainer = document.getElementById('toast-container');
  if (!toastContainer) return null;
  const toast = document.createElement('div');
  toast.className = `toast ${type}`;
  
  let iconHtml = '✓';
  if (type === 'error') iconHtml = '✗';
  else if (type === 'loading') iconHtml = '<span class="toast-hourglass">⏳</span>';

  let progressBarHtml = '';
  if (type === 'loading') {
    const isIndeterminate = progress === null || progress === undefined;
    const progressWidth = isIndeterminate ? 30 : Math.min(100, Math.max(0, progress));
    const barClass = isIndeterminate ? 'toast-progress-bar indeterminate' : 'toast-progress-bar';
    progressBarHtml = `
      <div class="toast-progress-track">
        <div class="${barClass}" style="width: ${progressWidth}%;"></div>
      </div>
    `;
  }
  
  toast.innerHTML = `
    <span class="toast-icon">${iconHtml}</span>
    <span class="toast-text">${escapeHtml(message)}</span>
    ${progressBarHtml}
  `;
  toastContainer.appendChild(toast);
  
  const textSpan = toast.querySelector('.toast-text');
  const progressBar = toast.querySelector('.toast-progress-bar');
  
  let timeoutId = null;
  if (type !== 'loading') {
    timeoutId = setTimeout(() => {
      toast.remove();
    }, 4000);
  }
  
  const toastHandle = {
    element: toast,
    updateProgress(percent, newText) {
      if (newText && textSpan) {
        textSpan.textContent = newText;
      }
      if (progressBar) {
        if (percent === null || percent === undefined) {
          progressBar.classList.add('indeterminate');
          progressBar.style.width = '30%';
        } else {
          progressBar.classList.remove('indeterminate');
          const clamped = Math.min(100, Math.max(0, percent));
          progressBar.style.width = `${clamped}%`;
        }
      }
    },
    dismiss() {
      if (timeoutId) clearTimeout(timeoutId);
      toast.remove();
    },
    complete(finalMessage) {
      this.updateProgress(100, finalMessage || 'Done');
      setTimeout(() => {
        this.dismiss();
      }, 600);
    }
  };

  return toastHandle;
}

function showLoadingToast(message, initialProgress = null) {
  return showToast(message, 'loading', initialProgress);
}

function initLogsTab() {
  const LOG_LEVELS = ["TRACE", "DEBUG", "INFO", "WARNING", "ERROR"];
  const slider = document.getElementById('log-verbosity-slider');
  const label = document.getElementById('log-verbosity-label');
  const btnSave = document.getElementById('btn-save-log-config');
  const btnRefresh = document.getElementById('btn-refresh-logs');
  const btnCopy = document.getElementById('btn-copy-logs');
  const logArea = document.getElementById('log-content-area');
  const activeFilename = document.getElementById('active-log-filename');

  if (!slider || !label || !btnSave || !btnRefresh || !btnCopy || !logArea || !activeFilename) return;

  // Handle slider input (visual change only)
  slider.addEventListener('input', () => {
    const val = parseInt(slider.value);
    label.textContent = LOG_LEVELS[val];
  });

  // Handle save button click
  btnSave.addEventListener('click', async () => {
    const val = parseInt(slider.value);
    const selectedLevel = LOG_LEVELS[val];
    try {
      btnSave.disabled = true;
      btnSave.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Saving...';
      await saveLogsConfig(selectedLevel);
      showToast(`Log verbosity level saved: ${selectedLevel}`, 'success');
      await refreshActiveLogContent();
    } catch (err) {
      showToast(`Failed to save log level: ${err.message}`, 'error');
    } finally {
      btnSave.disabled = false;
      btnSave.innerHTML = '<i class="fa-solid fa-save"></i> Save Log Settings';
    }
  });

  // Handle refresh click
  btnRefresh.addEventListener('click', refreshActiveLogContent);

  // Handle copy click
  btnCopy.addEventListener('click', () => {
    const textToCopy = logArea.innerText;
    navigator.clipboard.writeText(textToCopy).then(() => {
      showToast('Logs copied to clipboard', 'success');
    }).catch(err => {
      showToast(`Failed to copy logs: ${err.message}`, 'error');
    });
  });

  async function refreshActiveLogContent() {
    try {
      logArea.innerHTML = '<div class="log-line" style="color: #64748b; font-style: italic;"><i class="fa-solid fa-spinner fa-spin"></i> Fetching active logs...</div>';
      const info = await fetchActiveLog();
      activeFilename.textContent = info.filename || 'None';
      
      if (!info.content) {
        logArea.innerHTML = '<div class="log-line" style="color: #64748b; font-style: italic;">Log file is empty.</div>';
      } else {
        logArea.innerHTML = formatLogLines(info.content);
        logArea.scrollTop = logArea.scrollHeight;
      }
    } catch (err) {
      logArea.innerHTML = `<div class="log-line" style="color: #f87171;">Failed to load active log: ${escapeHtml(err.message)}</div>`;
    }
  }

  // Load initial settings
  async function loadLogsConfig() {
    try {
      const config = await fetchLogsConfig();
      const level = config.level || "INFO";
      const idx = LOG_LEVELS.indexOf(level);
      if (idx !== -1) {
        slider.value = idx;
        label.textContent = level;
      }
      await refreshActiveLogContent();
    } catch (err) {
      showToast(`Failed to load logs configuration: ${err.message}`, 'error');
    }
  }

  window._loadLogsConfig = loadLogsConfig;
}

function formatLogLines(text) {
  if (!text) return '<div class="log-line" style="color: #64748b; font-style: italic;">No logs found.</div>';
  const lines = text.split('\n');
  return lines.map(line => {
    if (!line.trim()) return '';
    
    let cssClass = 'log-line-info';
    if (line.includes(' - TRACE - ')) {
      cssClass = 'log-line-trace';
    } else if (line.includes(' - DEBUG - ')) {
      cssClass = 'log-line-debug';
    } else if (line.includes(' - INFO - ')) {
      cssClass = 'log-line-info';
    } else if (line.includes(' - WARNING - ')) {
      cssClass = 'log-line-warning';
    } else if (line.includes(' - ERROR - ')) {
      cssClass = 'log-line-error';
    }
    
    return `<div class="log-line ${cssClass}">${escapeHtml(line)}</div>`;
  }).join('');
}


function renderTemplatesEditor() {
  const container = document.getElementById('templates-editor-container');
  if (!container) return;
  container.innerHTML = '';
  
  if (!currentTemplates || currentTemplates.length === 0) {
    container.innerHTML = '<div style="color: var(--text-secondary); text-align: center; padding: 1rem;">No templates defined. Click "+ Add New Template" to add one.</div>';
    return;
  }
  
  currentTemplates.forEach((tpl, idx) => {
    const card = document.createElement('div');
    card.className = 'template-rule-row';
    card.style.cssText = 'display: flex; gap: 1rem; align-items: flex-start; padding: 1rem; background: rgba(255, 255, 255, 0.02); border: 1px solid var(--card-border); border-radius: 6px;';
    
    if (activeTestTemplateIndex === idx) {
      card.style.borderColor = 'var(--color-gold-bright)';
      card.style.background = 'rgba(197, 160, 89, 0.04)';
    }

    const setCardActive = () => {
      activeTestTemplateIndex = idx;
      const cards = container.querySelectorAll('.template-rule-row');
      cards.forEach((c, i) => {
        if (i === idx) {
          c.style.borderColor = 'var(--color-gold-bright)';
          c.style.background = 'rgba(197, 160, 89, 0.04)';
        } else {
          c.style.borderColor = 'var(--card-border)';
          c.style.background = 'rgba(255, 255, 255, 0.02)';
        }
      });
      updateTestPreview();
    };

    const actionDiv = document.createElement('div');
    actionDiv.style.cssText = 'flex: 1; display: flex; flex-direction: column; gap: 0.3rem;';
    actionDiv.innerHTML = '<label style="font-size: 0.75rem; color: var(--text-secondary); text-transform: uppercase;">Button Action Name</label>';
    const actionInput = document.createElement('input');
    actionInput.type = 'text';
    actionInput.className = 'form-input';
    actionInput.value = tpl.action || '';
    actionInput.placeholder = 'e.g. Solder';
    actionInput.style.padding = '0.5rem 0.75rem';
    actionInput.addEventListener('input', (e) => {
      tpl.action = e.target.value;
      checkSettingsChanges();
      updateTestPreview();
    });
    actionInput.addEventListener('focus', setCardActive);
    actionDiv.appendChild(actionInput);
    
    const templateDiv = document.createElement('div');
    templateDiv.style.cssText = 'flex: 3; display: flex; flex-direction: column; gap: 0.3rem;';
    templateDiv.innerHTML = '<label style="font-size: 0.75rem; color: var(--text-secondary); text-transform: uppercase;">Description Template Pattern</label>';
    const templateInput = document.createElement('textarea');
    templateInput.className = 'form-input';
    templateInput.rows = 2;
    templateInput.value = tpl.template || '';
    templateInput.placeholder = 'e.g. {action} {a.1} onto {a.2} using {t.1}';
    templateInput.style.cssText = 'padding: 0.5rem 0.75rem; resize: vertical; min-height: 2.5rem; font-family: inherit; line-height: 1.4;';
    templateInput.addEventListener('input', (e) => {
      tpl.template = e.target.value;
      checkSettingsChanges();
      updateTestPreview();
    });
    templateInput.addEventListener('focus', setCardActive);
    templateDiv.appendChild(templateInput);
    
    const actionsDiv = document.createElement('div');
    actionsDiv.style.cssText = 'display: flex; gap: 0.5rem; margin-top: 1.3rem;';
    
    const testBtn = document.createElement('button');
    testBtn.type = 'button';
    testBtn.className = 'btn btn-secondary';
    testBtn.style.padding = '0.5rem';
    testBtn.title = 'Test this template';
    testBtn.innerHTML = '<i class="fa-solid fa-flask"></i>';
    testBtn.addEventListener('click', setCardActive);
    
    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'btn btn-secondary btn-delete-cond-btn';
    delBtn.style.padding = '0.5rem';
    delBtn.innerHTML = '<i class="fa-solid fa-trash"></i>';
    delBtn.addEventListener('click', () => {
      currentTemplates.splice(idx, 1);
      if (activeTestTemplateIndex >= currentTemplates.length) {
        activeTestTemplateIndex = Math.max(0, currentTemplates.length - 1);
      }
      renderTemplatesEditor();
      checkSettingsChanges();
      updateTestPreview();
    });
    
    actionsDiv.appendChild(testBtn);
    actionsDiv.appendChild(delBtn);
    
    card.appendChild(actionDiv);
    card.appendChild(templateDiv);
    card.appendChild(actionsDiv);
    container.appendChild(card);
  });
}

function updateTestPreview() {
  const previewBox = document.getElementById('test-template-preview-box');
  if (!previewBox || !currentTemplates || currentTemplates.length === 0) {
    if (previewBox) previewBox.textContent = '';
    return;
  }
  
  const idx = Math.min(activeTestTemplateIndex, currentTemplates.length - 1);
  const activeTemplateObj = currentTemplates[idx >= 0 ? idx : 0];
  if (!activeTemplateObj) {
    previewBox.textContent = '';
    return;
  }
  
  const actionInput = document.getElementById('test-input-action');
  const a1Input = document.getElementById('test-input-a1');
  const a2Input = document.getElementById('test-input-a2');
  const a3Input = document.getElementById('test-input-a3');
  const t1Input = document.getElementById('test-input-t1');
  const t2Input = document.getElementById('test-input-t2');
  
  const action = actionInput ? actionInput.value : '';
  const a1 = a1Input ? a1Input.value : '"Nova Amplifier Outer Shell" (30-00062 Rev.A)';
  const a2 = a2Input ? a2Input.value : '"Main Logic Board" (20-00014 Rev.A)';
  const a3 = a3Input ? a3Input.value : '"Front Bezel" (30-00063 Rev.A)';
  const t1 = t1Input ? t1Input.value : '"Soldering Station" (90-00001 Rev.A)';
  const t2 = t2Input ? t2Input.value : '"Torque Driver" (90-00005 Rev.A)';
  
  const templateStr = activeTemplateObj.template || '';
  
  let preview = templateStr
    .replaceAll('{action}', action || (activeTemplateObj.action || 'Action'))
    .replaceAll('{a.1}', a1)
    .replaceAll('{a.2}', a2)
    .replaceAll('{a.3}', a3)
    .replaceAll('{t.1}', t1)
    .replaceAll('{t.2}', t2);
  
  for (let i = 1; i <= 20; i++) {
    const aToken = `{a.${i}}`;
    if (preview.includes(aToken)) {
      preview = preview.replaceAll(aToken, `[Slot ${aToken} not found]`);
    }
    const tToken = `{t.${i}}`;
    if (preview.includes(tToken)) {
      preview = preview.replaceAll(tToken, `[Slot ${tToken} not found]`);
    }
  }
    
  previewBox.textContent = preview;
}

if (typeof document !== 'undefined') {
  document.addEventListener('DOMContentLoaded', init);
}



// --- WI Templates Logic ---
let wiTemplates = [];

async function loadWiTemplates() {
  try {
    wiTemplates = await fetchWiTemplates();
    renderWiTemplates();
  } catch (e) {
    console.error(e);
  }
}

async function loadWiConfig() {
  try {
    const config = await fetchWiConfig();
    const input = document.getElementById('wi-filename-pattern');
    if (input && config.filename_pattern) {
      input.value = config.filename_pattern;
    }
  } catch (e) {
    console.error(e);
  }
}

async function handleSaveWiConfig() {
  const input = document.getElementById('wi-filename-pattern');
  if (!input) return;
  try {
    await saveWiConfig({ filename_pattern: input.value });
    alert('Config saved successfully');
  } catch (e) {
    alert('Error saving config: ' + e.message);
  }
}

async function handleUploadWiTemplate() {
  const nameInput = document.getElementById('new-wi-template-name');
  const fileInput = document.getElementById('new-wi-template-file');
  if (!nameInput.value || !fileInput.files.length) {
    alert("Please provide a name and select a .docx file");
    return;
  }
  
  try {
    const file = fileInput.files[0];
    await uploadWiTemplate(file, nameInput.value);
    nameInput.value = '';
    fileInput.value = '';
    await loadWiTemplates();
  } catch (e) {
    alert('Error uploading template: ' + e.message);
  }
}

function renderWiTemplates() {
  const container = document.getElementById('wi-templates-list');
  if (!container) return;
  
  container.innerHTML = '';
  if (wiTemplates.length === 0) {
    container.innerHTML = '<p>No templates found.</p>';
    return;
  }
  
  wiTemplates.forEach(t => {
    const card = document.createElement('div');
    card.className = 'template-card';
    card.style = 'border: 1px solid var(--border-color); padding: 15px; border-radius: 6px; margin-bottom: 10px; background: var(--bg-secondary);';
    
    const isValid = !!t.Valid;
    const isApproved = !!t.Approved;
    
    let badgeColor = 'orange';
    let badgeText = 'Unapproved (Warning: Unrecognized Tokens)';
    if (isValid) {
      badgeColor = 'green';
      badgeText = 'Valid';
    } else if (isApproved) {
      badgeColor = 'green';
      badgeText = 'Approved';
    }
    
    let tokensFound = [];
    try { tokensFound = JSON.parse(t['Tokens Found'] || '[]'); } catch(e){}
    let tokensInvalid = [];
    try { tokensInvalid = JSON.parse(t['Invalid Tokens'] || '[]'); } catch(e){}
    
    card.innerHTML = `
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
        <h4 style="margin:0;">${escapeHtml(t.Name)}</h4>
        <span style="background: ${badgeColor}; color: white; padding: 3px 8px; border-radius: 12px; font-size: 0.8em;">${badgeText}</span>
      </div>
      <p style="font-size: 0.9em; color: var(--text-secondary); margin-bottom: 5px;">File: ${escapeHtml(t.Filename)}</p>
      <div style="margin-bottom: 10px; font-size: 0.85em;">
        <strong>Found Tokens:</strong> ${tokensFound.map(x => `<span style="background:var(--bg-tertiary); padding: 2px 5px; border-radius:3px; margin: 2px; display:inline-block;">${escapeHtml(x)}</span>`).join('')}
      </div>
      ${tokensInvalid.length > 0 ? `
      <div style="margin-bottom: 10px; font-size: 0.85em; color: #ff9900;">
        <strong>Unrecognized Tokens (Ignored on Export):</strong> ${tokensInvalid.map(x => `<span style="background:rgba(255,150,0,0.1); padding: 2px 5px; border-radius:3px; margin: 2px; display:inline-block;">${escapeHtml(x)}</span>`).join('')}
      </div>` : ''}
      <div style="display: flex; gap: 10px; margin-top: 15px;">
        <label class="btn btn-sm" style="cursor: pointer;">
          Replace File
          <input type="file" style="display:none;" accept=".docx" onchange="window.handleReplaceTemplate(${t.id}, this)">
        </label>
        ${!isValid ? `
          <button class="btn btn-sm ${isApproved ? 'btn-secondary' : 'btn-success'}" onclick="window.handleApproveTemplate(${t.id}, ${!isApproved})">
            ${isApproved ? 'Revoke Approval' : 'Approve'}
          </button>
        ` : ''}
        <button class="btn btn-sm btn-danger" onclick="window.handleDeleteTemplate(${t.id})">Delete</button>
      </div>
    `;
    container.appendChild(card);
  });
}

window.handleApproveTemplate = async function(id, approved) {
  try {
    await approveWiTemplate(id, approved);
    await loadWiTemplates();
  } catch (e) {
    alert("Error updating template approval: " + e.message);
  }
};

window.handleReplaceTemplate = async function(id, input) {
  if (!input.files.length) return;
  try {
    await replaceWiTemplate(id, input.files[0]);
    await loadWiTemplates();
  } catch(e) {
    alert("Error replacing template: " + e.message);
  }
};

window.handleDeleteTemplate = async function(id) {
  if (!confirm("Delete this template?")) return;
  try {
    await deleteWiTemplate(id);
    await loadWiTemplates();
  } catch (e) {
    alert("Error deleting template: " + e.message);
  }
};

/* ==========================================================================
   Baserow Authentication Tab Handlers
   ========================================================================== */

function initAuthTab() {
  const btnToggleToken = document.getElementById('btn-toggle-token');
  const inputToken = document.getElementById('auth-input-token');
  if (btnToggleToken && inputToken) {
    btnToggleToken.addEventListener('click', () => {
      if (inputToken.type === 'password') {
        inputToken.type = 'text';
        btnToggleToken.innerHTML = '<i class="fa-regular fa-eye-slash"></i>';
      } else {
        inputToken.type = 'password';
        btnToggleToken.innerHTML = '<i class="fa-regular fa-eye"></i>';
      }
    });
  }

  const btnTogglePw = document.getElementById('btn-toggle-password');
  const inputPw = document.getElementById('auth-input-password');
  if (btnTogglePw && inputPw) {
    btnTogglePw.addEventListener('click', () => {
      if (inputPw.type === 'password') {
        inputPw.type = 'text';
        btnTogglePw.innerHTML = '<i class="fa-regular fa-eye-slash"></i>';
      } else {
        inputPw.type = 'password';
        btnTogglePw.innerHTML = '<i class="fa-regular fa-eye"></i>';
      }
    });
  }

  const inputEmail = document.getElementById('auth-input-email');

  [inputToken, inputPw, inputEmail].forEach(input => {
    if (input) {
      input.addEventListener('focus', function() {
        if (this.value && this.value.includes('•')) {
          this.select();
        }
      });
    }
  });

  const authInputIds = [
    'auth-input-host',
    'auth-input-port',
    'auth-input-token',
    'auth-input-email',
    'auth-input-password',
    'auth-input-db-id'
  ];
  authInputIds.forEach(id => {
    const el = document.getElementById(id);
    if (el) {
      el.addEventListener('input', checkSettingsChanges);
      el.addEventListener('change', checkSettingsChanges);
    }
  });

  const btnTest = document.getElementById('btn-auth-test');
  if (btnTest) {
    btnTest.addEventListener('click', handleTestAuth);
  }

  const btnSave = document.getElementById('btn-auth-save');
  if (btnSave) {
    btnSave.addEventListener('click', handleSaveAuth);
  }

  const btnBackupNow = document.getElementById('btn-backup-now');
  if (btnBackupNow) {
    btnBackupNow.addEventListener('click', handleCreateBackupNow);
  }

  const btnBackupRefresh = document.getElementById('btn-backup-refresh');
  if (btnBackupRefresh) {
    btnBackupRefresh.addEventListener('click', loadBackupsList);
  }

  loadAuthConfig();
}

function getAuthFormData() {
  const host = (document.getElementById('auth-input-host')?.value || '').trim();
  const port = (document.getElementById('auth-input-port')?.value || '').trim();
  const token = (document.getElementById('auth-input-token')?.value || '').trim();
  const email = (document.getElementById('auth-input-email')?.value || '').trim();
  const password = (document.getElementById('auth-input-password')?.value || '').trim();
  const dbId = (document.getElementById('auth-input-db-id')?.value || '').trim();

  return {
    host,
    port,
    token,
    admin_email: email,
    admin_password: password,
    database_id: dbId || null
  };
}

async function loadAuthConfig() {
  const container = document.getElementById('auth-tables-container');
  try {
    const config = await fetchAuthConfig();
    currentAuthConfig = config;
    originalAuthConfig = JSON.parse(JSON.stringify(config));

    const hostInput = document.getElementById('auth-input-host');
    const portInput = document.getElementById('auth-input-port');
    const tokenInput = document.getElementById('auth-input-token');
    const emailInput = document.getElementById('auth-input-email');
    const pwInput = document.getElementById('auth-input-password');
    const dbIdInput = document.getElementById('auth-input-db-id');

    if (hostInput && config.host !== undefined) hostInput.value = config.host;
    if (portInput && config.port !== undefined) portInput.value = config.port || '';
    if (tokenInput) {
      if (config.has_token && config.token_preview) {
        tokenInput.value = config.token_preview;
      } else if (config.token !== undefined) {
        tokenInput.value = config.token;
      }
    }
    if (emailInput) {
      if (config.has_admin_email && config.admin_email_preview) {
        emailInput.value = config.admin_email_preview;
      } else if (config.admin_email) {
        emailInput.value = config.admin_email;
      }
    }
    if (pwInput) {
      if (config.has_admin_password && config.admin_password_preview) {
        pwInput.value = config.admin_password_preview;
      } else if (config.admin_password) {
        pwInput.value = config.admin_password;
      }
    }
    if (dbIdInput) dbIdInput.value = config.database_id || '';

    updateAuthStatusUI(config);
    renderAuthTables(config.tables);
    checkSettingsChanges();
    await loadBackupsList();
  } catch (err) {
    if (container) {
      container.innerHTML = `<div class="auth-pill pill-danger" style="padding: 1rem; text-align: center;">Failed to load Baserow schema configuration: ${escapeHtml(err.message)}</div>`;
    }
  }
}

function updateAuthStatusUI(config) {
  const warningNavBadge = document.getElementById('auth-nav-warning');
  const tokenWarningBox = document.getElementById('auth-token-warning');
  const tokenWarningText = document.getElementById('auth-token-warning-text');
  const schemaBadge = document.getElementById('auth-overall-schema-badge');
  const tokenStatusBadge = document.getElementById('auth-token-status-badge');
  const tokenStatusMsg = document.getElementById('auth-token-status-msg');
  const jwtStatusBadge = document.getElementById('auth-jwt-status-badge');
  const jwtStatusMsg = document.getElementById('auth-jwt-status-msg');

  if (warningNavBadge) {
    warningNavBadge.style.display = config.is_complete ? 'none' : 'inline-flex';
  }

  // API Token status
  if (tokenStatusBadge) {
    if (config.has_token && config.token_valid) {
      tokenStatusBadge.innerHTML = '<span class="auth-pill pill-success"><i class="fa-solid fa-circle-check"></i> Valid & Active</span>';
    } else if (config.has_token && !config.token_valid) {
      tokenStatusBadge.innerHTML = '<span class="auth-pill pill-danger"><i class="fa-solid fa-triangle-exclamation"></i> Invalid Token</span>';
    } else {
      tokenStatusBadge.innerHTML = '<span class="auth-pill pill-neutral"><i class="fa-solid fa-circle-question"></i> Not Configured</span>';
    }
  }

  if (tokenStatusMsg) {
    if (config.has_token && config.token_valid) {
      tokenStatusMsg.innerHTML = '<span style="color: #4ade80;"><i class="fa-solid fa-check"></i> Stored API token is verified with database row access.</span>';
    } else if (config.has_token && !config.token_valid) {
      tokenStatusMsg.innerHTML = `<span style="color: #f87171;"><i class="fa-solid fa-xmark"></i> ${escapeHtml(config.token_warning || 'Token validation failed.')}</span>`;
    } else {
      tokenStatusMsg.innerHTML = '<span style="color: var(--text-secondary);">No API token stored. Enter token above and click Save.</span>';
    }
  }

  if (tokenWarningBox) {
    if (config.token_warning && !config.token_valid) {
      tokenWarningBox.style.display = 'block';
      if (tokenWarningText) tokenWarningText.textContent = config.token_warning;
    } else {
      tokenWarningBox.style.display = 'none';
    }
  }

  // JWT Admin status
  if (jwtStatusBadge) {
    if (config.jwt_provided && config.jwt_valid) {
      jwtStatusBadge.innerHTML = '<span class="auth-pill pill-success"><i class="fa-solid fa-circle-check"></i> Authenticated</span>';
    } else if (config.jwt_provided && !config.jwt_valid) {
      jwtStatusBadge.innerHTML = '<span class="auth-pill pill-danger"><i class="fa-solid fa-triangle-exclamation"></i> Auth Failed</span>';
    } else {
      jwtStatusBadge.innerHTML = '<span class="auth-pill pill-neutral"><i class="fa-solid fa-circle-info"></i> Optional (Not Set)</span>';
    }
  }

  if (jwtStatusMsg) {
    if (config.jwt_provided && config.jwt_valid) {
      jwtStatusMsg.innerHTML = '<span style="color: #4ade80;"><i class="fa-solid fa-check"></i> Admin credentials verified for automated schema discovery & sync.</span>';
    } else if (config.jwt_provided && !config.jwt_valid) {
      jwtStatusMsg.innerHTML = `<span style="color: #f87171;"><i class="fa-solid fa-xmark"></i> ${escapeHtml(config.jwt_message || 'Admin authentication failed.')}</span>`;
    } else {
      jwtStatusMsg.innerHTML = '<span style="color: var(--text-secondary);">Optional credentials for automated schema creation and table discovery.</span>';
    }
  }

  // Overall Schema status
  if (schemaBadge) {
    if (config.is_complete) {
      schemaBadge.innerHTML = '<span class="auth-pill pill-success"><i class="fa-solid fa-circle-check"></i> Schema Ready & Complete</span>';
    } else {
      schemaBadge.innerHTML = '<span class="auth-pill pill-danger"><i class="fa-solid fa-triangle-exclamation"></i> Schema Incomplete</span>';
    }
  }
}

function renderAuthTables(tables) {
  const container = document.getElementById('auth-tables-container');
  if (!container) return;
  if (!tables || Object.keys(tables).length === 0) {
    container.innerHTML = '<div style="color: var(--text-secondary); padding: 1rem;">No table schema information available.</div>';
    return;
  }

  container.innerHTML = '';
  Object.entries(tables).forEach(([tableName, tableData]) => {
    const card = document.createElement('div');
    card.className = `auth-table-card ${tableData.found ? 'valid' : 'invalid'}`;

    const tableIdText = tableData.id ? `ID: ${tableData.id}` : 'Unassigned';
    const statusPillClass = tableData.found ? 'pill-success' : 'pill-danger';
    const statusPillIcon = tableData.found ? 'fa-check' : 'fa-triangle-exclamation';
    const statusPillLabel = tableData.found ? (tableData.all_fields_found ? 'Valid & Linked' : 'Table Linked (Partial Fields)') : 'Table Missing';

    let fieldsHtml = '';
    if (tableData.fields && tableData.fields.length > 0) {
      fieldsHtml = `
        <div style="font-size: 0.75rem; text-transform: uppercase; color: var(--text-secondary); font-weight: 600; margin-top: 0.5rem; margin-bottom: 0.25rem;">Required Fields:</div>
        <div class="auth-fields-grid">
          ${tableData.fields.map(f => `
            <div class="auth-field-badge ${f.found ? 'found' : 'missing'}" title="${f.found ? `Field verified in Baserow (ID: ${escapeHtml(f.id || 'N/A')}, Type: ${escapeHtml(f.type)})` : 'Field not found in table'}">
              <div style="display: flex; align-items: center; gap: 0.35rem; min-width: 0;">
                <i class="fa-solid ${f.found ? 'fa-check' : 'fa-xmark'}" style="color: ${f.found ? '#4ade80' : '#f87171'}; font-size: 0.75rem;"></i>
                <span class="auth-field-name">${escapeHtml(f.actual_name || f.name)}</span>
                ${f.primary ? '<span style="font-size: 0.65rem; background: var(--bg-tertiary, #374151); color: var(--text-secondary); padding: 1px 4px; border-radius: 3px; margin-left: 2px;">Primary</span>' : ''}
              </div>
              <span class="auth-field-type">${escapeHtml(f.id ? `ID ${f.id}` : f.type)}</span>
            </div>
          `).join('')}
        </div>
      `;
    }

    card.innerHTML = `
      <div class="auth-table-header">
        <div class="auth-table-title">
          <i class="fa-solid ${tableData.found ? 'fa-table' : 'fa-table-cells'}"></i>
          <span>${escapeHtml(tableName)}</span>
          <span style="font-family: monospace; font-size: 0.75rem; color: var(--text-secondary); font-weight: normal; margin-left: 0.5rem;">(${escapeHtml(tableData.env_var)})</span>
        </div>
        <div style="display: flex; align-items: center; gap: 0.5rem;">
          <span class="auth-pill pill-neutral">${escapeHtml(tableIdText)}</span>
          <span class="auth-pill ${statusPillClass}"><i class="fa-solid ${statusPillIcon}"></i> ${statusPillLabel}</span>
        </div>
      </div>
      ${fieldsHtml}
    `;
    container.appendChild(card);
  });
}

async function handleTestAuth() {
  const btnTest = document.getElementById('btn-auth-test');
  if (btnTest) {
    btnTest.disabled = true;
    btnTest.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Testing...';
  }
  try {
    const formData = getAuthFormData();
    const result = await testAuthConfig(formData);
    updateAuthStatusUI(result);
    renderAuthTables(result.tables);

    if (result.is_complete) {
      showToast('Connection and Baserow schema verified successfully!', 'success');
    } else if (result.is_connected && !result.token_valid) {
      showToast(`Connected to server, but API token warning: ${result.token_warning || 'Token invalid'}`, 'warning');
    } else if (!result.is_connected) {
      showToast(`Cannot reach Baserow: ${result.connection_message || 'Connection failed'}`, 'error');
    } else {
      showToast('Connection test finished. Some tables or fields are still missing.', 'warning');
    }
  } catch (err) {
    showToast(`Test failed: ${err.message}`, 'error');
  } finally {
    if (btnTest) {
      btnTest.disabled = false;
      btnTest.innerHTML = '<i class="fa-solid fa-plug"></i> Test Connection';
    }
  }
}

async function handleSaveAuth() {
  const btnSave = document.getElementById('btn-auth-save');
  if (btnSave) {
    btnSave.disabled = true;
    btnSave.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Saving...';
  }
  try {
    const formData = getAuthFormData();
    const result = await saveAuthConfig(formData);
    const schema = result.schema || result;
    currentAuthConfig = schema;
    originalAuthConfig = JSON.parse(JSON.stringify(schema));

    const hostInput = document.getElementById('auth-input-host');
    const portInput = document.getElementById('auth-input-port');
    if (hostInput && schema.host !== undefined) hostInput.value = schema.host;
    if (portInput && schema.port !== undefined) portInput.value = schema.port || '';

    updateAuthStatusUI(schema);
    renderAuthTables(schema.tables);
    await checkGlobalAuthStatus();
    checkSettingsChanges();

    showToast('Baserow configuration saved to .env & validated successfully!', 'success');
    return schema;
  } catch (err) {
    showToast(`Failed to save authentication settings: ${err.message}`, 'error');
    throw err;
  } finally {
    if (btnSave) {
      btnSave.disabled = false;
      btnSave.innerHTML = '<i class="fa-solid fa-floppy-disk"></i> Save & Validate';
    }
  }
}

function formatBytes(bytes) {
  if (!bytes || bytes === 0) return '0 B';
  const k = 1024;
  const sizes = ['B', 'KB', 'MB', 'GB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
}

async function loadBackupsList() {
  const container = document.getElementById('backup-list-container');
  if (!container) return;

  try {
    const backups = await fetchBackupsList();
    renderBackupsList(backups);
  } catch (err) {
    container.innerHTML = `<div class="auth-pill pill-danger" style="padding: 0.75rem; text-align: center;">Failed to load backups: ${escapeHtml(err.message)}</div>`;
  }
}

function renderBackupsList(backups) {
  const container = document.getElementById('backup-list-container');
  if (!container) return;

  if (!backups || backups.length === 0) {
    container.innerHTML = `
      <div style="background: rgba(0,0,0,0.2); border: 1px dashed rgba(255,255,255,0.1); border-radius: 6px; padding: 2rem 1rem; text-align: center; color: var(--text-secondary);">
        <i class="fa-solid fa-box-archive" style="font-size: 1.8rem; margin-bottom: 0.5rem; opacity: 0.5;"></i>
        <div>No database backups created yet.</div>
        <div style="font-size: 0.8rem; margin-top: 0.25rem;">Click "Create Backup Now" to create your first archive.</div>
      </div>
    `;
    return;
  }

  container.innerHTML = '';
  backups.forEach(b => {
    const m = b.metrics || {};
    const card = document.createElement('div');
    const isThursday = b.is_thursday || b.retention_policy === '52_weeks_thursday';
    const isSafety = b.backup_type === 'safety_pre_restore';

    card.className = `backup-item-card ${isThursday ? 'thursday-retained' : ''} ${isSafety ? 'safety-backup' : ''}`;

    let retentionBadge = '';
    if (isThursday) {
      retentionBadge = '<span class="auth-pill pill-info" title="Thursday backup retained for 52 weeks (1 year)"><i class="fa-solid fa-calendar-week"></i> 52-Week Retention</span>';
    } else if (isSafety) {
      retentionBadge = '<span class="auth-pill pill-warning" title="Pre-restore automated safety backup"><i class="fa-solid fa-shield-halved"></i> Safety Pre-Restore</span>';
    } else if (b.backup_type === 'daily') {
      retentionBadge = '<span class="auth-pill pill-neutral" title="Daily backup retained for 14 days"><i class="fa-solid fa-calendar-day"></i> 14-Day Retention</span>';
    } else {
      retentionBadge = '<span class="auth-pill pill-neutral"><i class="fa-solid fa-user"></i> Manual Backup</span>';
    }

    const dateStr = b.created_at_display || (b.timestamp ? new Date(b.timestamp).toLocaleString() : b.backup_id);
    const failedTables = (b.errors || []).filter(e => !e.attachment).map(e => e.table);
    const incompleteBadge = b.complete === false
      ? `<span class="auth-pill pill-danger" title="${escapeHtml('Could not read: ' + failedTables.join(', '))}"><i class="fa-solid fa-triangle-exclamation"></i> Incomplete</span>`
      : '';

    card.innerHTML = `
      <div class="backup-info-main">
        <div class="backup-timestamp-row">
          <span class="backup-timestamp-text"><i class="fa-solid fa-file-zipper" style="color: var(--color-gold-bright); margin-right: 0.35rem;"></i>${escapeHtml(dateStr)}</span>
          ${retentionBadge}
          ${incompleteBadge}
        </div>
        <div class="backup-metrics-row">
          <span class="backup-metric-pill" title="BOM Items count"><i class="fa-solid fa-microchip"></i> <strong>${m.bom_items_count ?? 0}</strong> BOM</span>
          <span class="backup-metric-pill" title="Assembly Instruction Steps"><i class="fa-solid fa-list-ol"></i> <strong>${m.instruction_steps_count ?? 0}</strong> Steps</span>
          <span class="backup-metric-pill" title="Media Images & Attachments"><i class="fa-solid fa-image"></i> <strong>${m.images_count ?? 0}</strong> Images</span>
          <span class="backup-metric-pill" title="Total Database Rows"><i class="fa-solid fa-table-cells"></i> <strong>${m.total_rows_count ?? 0}</strong> Rows</span>
          <span class="backup-metric-pill" title="Archive File Size"><i class="fa-solid fa-hard-drive"></i> ${formatBytes(m.archive_size_bytes)}</span>
        </div>
      </div>
      <div class="backup-actions-group">
        <button class="btn btn-secondary btn-backup-action btn-restore-action" data-id="${escapeHtml(b.backup_id)}" title="Restore this backup to Baserow"><i class="fa-solid fa-rotate-left"></i> Restore</button>
        <a href="/api/backup/download/${encodeURIComponent(b.backup_id)}" class="btn btn-secondary btn-backup-action" download title="Download ZIP Archive"><i class="fa-solid fa-download"></i> Download</a>
        <button class="btn btn-danger btn-backup-action btn-delete-action" data-id="${escapeHtml(b.backup_id)}" title="Delete Backup Archive"><i class="fa-solid fa-trash-can"></i></button>
      </div>
    `;

    const btnRestore = card.querySelector('.btn-restore-action');
    if (btnRestore) {
      btnRestore.addEventListener('click', () => handleRestoreBackup(b.backup_id));
    }

    const btnDelete = card.querySelector('.btn-delete-action');
    if (btnDelete) {
      btnDelete.addEventListener('click', () => handleDeleteBackup(b.backup_id));
    }

    container.appendChild(card);
  });
}

async function handleCreateBackupNow() {
  const btn = document.getElementById('btn-backup-now');
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Archiving...';
  }
  try {
    const res = await createBackup({ type: 'manual', note: 'Created via web interface' });
    showToast(`Backup archive created successfully (${formatBytes(res.metrics?.archive_size_bytes)})!`, 'success');
    await loadBackupsList();
  } catch (err) {
    showToast(`Failed to create backup: ${err.message}`, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = '<i class="fa-solid fa-cloud-arrow-down"></i> Create Backup Now';
    }
  }
}

async function handleRestoreBackup(backupId) {
  if (!confirm(`Are you sure you want to restore backup '${backupId}'?\n\nAn automated safety backup will be created before live data is restored.\n\nProceed?`)) {
    return;
  }

  try {
    showToast(`Restoring backup ${backupId}... Please wait.`, 'info');
    const res = await restoreBackup(backupId);
    showToast(`Database restored successfully from ${backupId}!`, 'success');
    await loadAuthConfig();
    await loadBackupsList();
    await checkGlobalAuthStatus();
  } catch (err) {
    showToast(`Failed to restore backup: ${err.message}`, 'error');
  }
}

async function handleDeleteBackup(backupId) {
  if (!confirm(`Are you sure you want to permanently delete backup archive '${backupId}'?`)) {
    return;
  }

  try {
    await deleteBackup(backupId);
    showToast(`Backup ${backupId} deleted.`, 'success');
    await loadBackupsList();
  } catch (err) {
    showToast(`Failed to delete backup: ${err.message}`, 'error');
  }
}

export {
  init,
  loadSettingsData,
  renderTemplatesEditor,
  updateTestPreview,
  saveSettingsChanges,
  revertSettings,
  hasUnsavedSettingsChanges,
  currentTemplates,
  originalTemplates,
  initAuthTab,
  loadAuthConfig,
  renderAuthTables,
  handleTestAuth,
  handleSaveAuth,
  getAuthFormData,
  updateAuthStatusUI,
  loadBackupsList,
  renderBackupsList,
  handleCreateBackupNow,
  handleRestoreBackup,
  handleDeleteBackup
};


