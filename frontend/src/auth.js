// Sign-in support for every page of the BOM tool.
//
// - Asks the backend who is signed in (/api/me). With sign-in on and no session, it sends the
//   browser to /api/login, which goes to Pocket ID and comes back to the same page.
// - Shows "name (role)" and a Sign out button in the header.
// - Puts era-role-<role> on <body>, so controls a role cannot use are hidden. The backend is the
//   real gate: it refuses those requests anyway, and the user then sees a short message.
// - Adds the X-ERA-Request header to write requests (the backend refuses writes without it).
import { escapeHtml } from './escape.js';

export const API_BASE_URL = import.meta.env.VITE_API_URL || 'http://localhost:5000';
export const CSRF_HEADER = 'X-ERA-Request';

const SAFE_METHODS = ['GET', 'HEAD', 'OPTIONS'];

// Controls that change data (hidden for viewers) and admin-only controls (hidden for editors too).
export const EDITOR_CONTROLS = [
  '#btn-duplicate', '#btn-revert', '#btn-save', '#btn-add-item-trigger', '#btn-edit-category',
  '#btn-add-instruction-set', '#btn-upload-datasheet', '#btn-add-contained', '#btn-add-containing',
  '#btn-delete-instruction-set', '#btn-add-step', '#btn-delete-assembly-relation', '#btn-confirm-assembly',
  '#btn-add-mfg-trigger', '#btn-mfg-revert', '#btn-mfg-save', '#btn-mfg-delete', '#btn-mfg-browse-logo',
  '#btn-mfg-remove-logo', '#btn-mfg-own-supplier', '#btn-supplier-revert', '#btn-supplier-save',
  '#btn-supplier-unlink', '#btn-supplier-delete', '#btn-supplier-browse-logo', '#btn-supplier-remove-logo',
  '#btn-add-contact-trigger', '#btn-create-supplier-in-picker', '#btn-confirm-save-contact',
  '.requires-editor',
];
export const ADMIN_CONTROLS = ['#menu-item-settings', '.requires-admin'];

function isApiUrl(url) {
  const text = typeof url === 'string' ? url : (url && url.url) || '';
  return text.startsWith(API_BASE_URL) || text.startsWith('/api/');
}

export function loginUrl(here = window.location) {
  const next = `${here.pathname}${here.search}${here.hash}`;
  return `${API_BASE_URL}/api/login?next=${encodeURIComponent(next)}`;
}

let notified = false;
function showNotice(message) {
  if (typeof document === 'undefined') return;
  let box = document.getElementById('era-auth-notice');
  if (!box) {
    box = document.createElement('div');
    box.id = 'era-auth-notice';
    box.setAttribute('role', 'alert');
    box.style.cssText = 'position:fixed;bottom:1.5rem;left:50%;transform:translateX(-50%);z-index:20000;'
      + 'background:#3a1f1f;color:#fff;border:1px solid #c55;border-radius:8px;padding:0.75rem 1.25rem;'
      + 'font-size:0.9rem;box-shadow:0 4px 16px rgba(0,0,0,0.4);max-width:90vw;';
    document.body.appendChild(box);
  }
  box.textContent = message;
  box.style.display = 'block';
  clearTimeout(box._hideTimer);
  box._hideTimer = setTimeout(() => { box.style.display = 'none'; }, 6000);
}

// Wrap fetch: add the CSRF header to API writes; handle "sign in" and "not allowed" answers.
export function installFetchWrapper(target = window, navigate = (url) => window.location.assign(url)) {
  if (target.fetch && target.fetch.__eraWrapped) return;
  const original = target.fetch.bind(target);
  const wrapped = async (input, init = {}) => {
    if (!isApiUrl(input)) return original(input, init);
    const method = String(init.method || (input && input.method) || 'GET').toUpperCase();
    let options = init;
    if (!SAFE_METHODS.includes(method)) {
      const headers = new Headers(init.headers || (input && input.headers) || {});
      headers.set(CSRF_HEADER, '1');
      options = { ...init, headers };
    }
    const res = await original(input, options);
    if (res.status === 401 || res.status === 403) {
      let body = null;
      try { body = await res.clone().json(); } catch { body = null; }
      if (res.status === 401 && body && body.error === 'auth_required' && !notified) {
        notified = true;
        navigate(loginUrl());
      } else if (res.status === 403 && body && body.error === 'forbidden') {
        showNotice(body.message || 'Your role does not allow this action.');
      }
    }
    return res;
  };
  wrapped.__eraWrapped = true;
  target.fetch = wrapped;
}

export function applyRole(role, doc = document) {
  const body = doc.body;
  if (!body) return;
  ['viewer', 'editor', 'admin'].forEach((r) => body.classList.remove(`era-role-${r}`));
  if (role) body.classList.add(`era-role-${role}`);
  if (!doc.getElementById('era-role-style')) {
    const style = doc.createElement('style');
    style.id = 'era-role-style';
    style.textContent =
      `body.era-role-viewer :is(${EDITOR_CONTROLS.join(',')}) { display: none !important; }\n`
      + `body.era-role-viewer :is(${ADMIN_CONTROLS.join(',')}),`
      + ` body.era-role-editor :is(${ADMIN_CONTROLS.join(',')}) { display: none !important; }\n`
      + '.era-user-badge { display:inline-flex; align-items:center; gap:0.5rem; margin-right:0.75rem;'
      + ' font-size:0.8rem; color: var(--text-secondary, #bbb); }\n'
      + '.era-user-badge button { background:none; border:1px solid rgba(197,160,89,0.35); color: inherit;'
      + ' border-radius:4px; padding:0.15rem 0.5rem; cursor:pointer; font-size:0.75rem; }';
    doc.head.appendChild(style);
  }
}

export function renderUserBadge(user, doc = document, onSignOut = signOut) {
  const anchor = doc.querySelector('.api-status');
  if (!anchor || doc.getElementById('era-user-badge')) return;
  const badge = doc.createElement('span');
  badge.id = 'era-user-badge';
  badge.className = 'era-user-badge';
  badge.innerHTML = `<span title="Signed in">${escapeHtml(user.name || user.username)} `
    + `<em>(${escapeHtml(user.role)})</em></span><button type="button" id="btn-sign-out">Sign out</button>`;
  anchor.insertBefore(badge, anchor.firstChild);
  badge.querySelector('#btn-sign-out').addEventListener('click', onSignOut);
}

export async function signOut() {
  let target = '/';
  try {
    const res = await fetch(`${API_BASE_URL}/api/logout`, { method: 'POST', headers: { [CSRF_HEADER]: '1' } });
    const body = await res.json();
    if (body && body.logout_url) target = body.logout_url;
  } catch { /* already signed out */ }
  window.location.assign(target);
}

// Returns the signed-in user, null when sign-in is off, or redirects to sign-in.
export async function startAuth({ navigate = (url) => window.location.assign(url) } = {}) {
  installFetchWrapper(window, navigate);
  let me;
  try {
    const res = await fetch(`${API_BASE_URL}/api/me`);
    me = await res.json();
  } catch {
    return null;   // backend offline: the page shows its own status
  }
  if (!me || me.auth_mode !== 'on') return null;
  if (!me.user) {
    navigate(loginUrl());
    return null;
  }
  applyRole(me.user.role);
  renderUserBadge(me.user);
  if (window.location.pathname.endsWith('/settings.html') && me.user.role !== 'admin') {
    showNotice('Settings are for admins. Your changes here would be refused.');
  }
  return me.user;
}

if (typeof window !== 'undefined' && typeof document !== 'undefined' && !import.meta.env?.VITEST) {
  installFetchWrapper(window);   // before any page script sends a request
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => { startAuth(); });
  } else {
    startAuth();
  }
}
