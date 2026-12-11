// Work instruction .docx export dialog. Importing this module wires up its buttons.

import { escapeHtml } from '../escape.js';
import { exportWiDocument, fetchWiTemplates } from '../api.js';
import { showToast } from './ui.js';
import { currentInstructionParentId, currentInstructionSetIndex } from './state.js';

let wiExportParentId = null;
let wiExportSetIndex = null;

export async function openWiExportModal(parentId, setIndex) {
  wiExportParentId = parentId;
  wiExportSetIndex = setIndex;
  
  const modal = document.getElementById('wi-export-modal');
  const select = document.getElementById('wi-template-select');
  if (!modal || !select) return;
  
  select.innerHTML = '<option value="">Loading...</option>';
  modal.style.display = 'flex';
  setTimeout(() => { modal.classList.add('open'); }, 10);
  
  try {
    const templates = await fetchWiTemplates();
    const validTemplates = (templates || []).filter(t => t.Valid || t.Approved);
    
    if (validTemplates.length === 0) {
      select.innerHTML = '<option value="">No valid templates found</option>';
      document.getElementById('btn-wi-export-confirm').disabled = true;
    } else {
      select.innerHTML = validTemplates.map(t => `<option value="${escapeHtml(t.id)}">${escapeHtml(t.Name)}</option>`).join('');
      document.getElementById('btn-wi-export-confirm').disabled = false;
    }
  } catch (err) {
    select.innerHTML = '<option value="">Failed to load templates</option>';
    document.getElementById('btn-wi-export-confirm').disabled = true;
  }
}

document.getElementById('btn-close-wi-export')?.addEventListener('click', () => {
  const modal = document.getElementById('wi-export-modal');
  if (modal) {
    modal.classList.remove('open');
    setTimeout(() => { modal.style.display = 'none'; }, 300);
  }
});

document.getElementById('btn-wi-export-cancel')?.addEventListener('click', () => {
  const modal = document.getElementById('wi-export-modal');
  if (modal) {
    modal.classList.remove('open');
    setTimeout(() => { modal.style.display = 'none'; }, 300);
  }
});

document.getElementById('btn-wi-export-confirm')?.addEventListener('click', async () => {
  const templateId = document.getElementById('wi-template-select').value;
  if (!templateId) return;
  
  const btn = document.getElementById('btn-wi-export-confirm');
  const origText = btn.textContent;
  btn.textContent = 'Exporting...';
  btn.disabled = true;
  
  try {
    const res = await exportWiDocument(wiExportParentId, wiExportSetIndex, templateId);
    const blob = await res.blob();
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    
    const contentDisposition = res.headers.get('Content-Disposition');
    let fileName = 'Export.docx';
    if (contentDisposition && contentDisposition.indexOf('filename=') !== -1) {
        const matches = /filename[^;=\n]*=((['"]).*?\2|[^;\n]*)/.exec(contentDisposition);
        if (matches != null && matches[1]) {
            fileName = matches[1].replace(/['"]/g, '');
        }
    }
    a.download = fileName;
    document.body.appendChild(a);
    a.click();
    window.URL.revokeObjectURL(url);
    a.remove();
    
    const modal = document.getElementById('wi-export-modal');
    if (modal) {
      modal.classList.remove('open');
      setTimeout(() => { modal.style.display = 'none'; }, 300);
    }
    showToast('Export successful!', 'success');
  } catch (err) {
    showToast(err.message, 'error');
  } finally {
    btn.textContent = origText;
    btn.disabled = false;
  }
});

document.getElementById('btn-export-instruction-set')?.addEventListener('click', () => {
  if (currentInstructionParentId && currentInstructionSetIndex !== null) {
    openWiExportModal(currentInstructionParentId, currentInstructionSetIndex);
  }
});

