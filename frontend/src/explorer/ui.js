// Shared UI helpers of the BOM explorer: busy buttons, toasts, confirm dialog, search highlighting.

import { isBusy, setIsBusy } from './state.js';
import { escapeHtml } from '../escape.js';

export function setButtonLoading(btn, loadingHtml = '<i class="fa-solid fa-spinner fa-spin"></i>') {
  if (!btn) return () => {};
  const original = btn.innerHTML;
  const wasDisabled = btn.disabled;
  btn.disabled = true;
  btn.innerHTML = loadingHtml;
  return () => {
    btn.innerHTML = original;
    btn.disabled = wasDisabled;
  };
}

export async function withBusy(btn, fn, loadingHtml) {
  if (isBusy) return;
  setIsBusy(true);
  document.body.classList.add('ui-busy');
  const restore = setButtonLoading(btn, loadingHtml);
  try {
    return await fn();
  } finally {
    restore();
    setIsBusy(false);
    document.body.classList.remove('ui-busy');
  }
}

export function highlightText(text, query) {
  if (!text) return '';
  const safeText = escapeHtml(text);
  if (!query) return safeText;

  const safeQuery = escapeHtml(query);
  const escapedQuery = safeQuery.replace(/[-\/\\^$*+?.()|[\]{}]/g, '\\$&');
  const regex = new RegExp(`(${escapedQuery})`, 'gi');
  return safeText.replace(regex, '<mark>$1</mark>');
}

export function showToast(message, type = 'success', progress = null) {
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

export function showLoadingToast(message, initialProgress = null) {
  return showToast(message, 'loading', initialProgress);
}

export function showConfirmModal(title, message, previewHtml, onAccept) {
  const modal = document.getElementById('confirm-modal');
  const titleEl = document.getElementById('confirm-modal-title');
  const messageEl = document.getElementById('confirm-modal-message');
  const previewEl = document.getElementById('confirm-modal-preview');
  const btnClose = document.getElementById('btn-close-confirm');
  const btnCancel = document.getElementById('btn-confirm-cancel');
  const btnAccept = document.getElementById('btn-confirm-accept');

  if (!modal || !titleEl || !messageEl || !btnAccept) return;

  titleEl.textContent = title;
  messageEl.textContent = message;
  
  if (previewEl) {
    previewEl.innerHTML = previewHtml || '';
  }

  modal.style.display = 'flex';
  modal.offsetHeight; // force reflow
  modal.classList.add('open');

  const closeModal = () => {
    modal.classList.remove('open');
    setTimeout(() => {
      modal.style.display = 'none';
    }, 300);
    cleanup();
  };

  const handleAccept = () => {
    onAccept();
    closeModal();
  };

  const cleanup = () => {
    btnAccept.removeEventListener('click', handleAccept);
    btnCancel?.removeEventListener('click', closeModal);
    btnClose?.removeEventListener('click', closeModal);
    modal.removeEventListener('click', handleOverlayClick);
  };

  const handleOverlayClick = (e) => {
    if (e.target === modal) {
      closeModal();
    }
  };

  btnAccept.addEventListener('click', handleAccept);
  btnCancel?.addEventListener('click', closeModal);
  btnClose?.addEventListener('click', closeModal);
  modal.addEventListener('click', handleOverlayClick);
}
