import { describe, it, expect, vi, beforeEach } from 'vitest';
import {
  API_BASE_URL, installFetchWrapper, applyRole, renderUserBadge, startAuth, loginUrl,
} from '../src/auth.js';

function jsonResponse(status, body) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('fetch wrapper', () => {
  let target;
  let navigate;
  beforeEach(() => {
    navigate = vi.fn();
    target = { fetch: vi.fn(async () => jsonResponse(200, {})) };
  });

  it('sends people to sign in when the API says auth_required', async () => {
    const inner = vi.fn(async () => jsonResponse(401, { error: 'auth_required' }));
    target = { fetch: inner };
    installFetchWrapper(target, navigate);
    await target.fetch(`${API_BASE_URL}/api/manufacturers`);
    expect(navigate).toHaveBeenCalledWith(expect.stringContaining(`${API_BASE_URL}/api/login?next=`));
  });

  it('shows the role message when an action is forbidden', async () => {
    const inner = vi.fn(async () => jsonResponse(403, { error: 'forbidden', message: "Your role is 'viewer'; this action needs 'editor'." }));
    target = { fetch: inner };
    installFetchWrapper(target, navigate);
    const res = await target.fetch(`${API_BASE_URL}/api/bom/items/7`, { method: 'PATCH' });
    expect(res.status).toBe(403);
    expect(document.getElementById('era-auth-notice').textContent).toContain("needs 'editor'");
  });

  it('puts the header on the request it forwards', async () => {
    const inner = vi.fn(async () => jsonResponse(200, {}));
    target = { fetch: inner };
    installFetchWrapper(target, navigate);
    await target.fetch(`${API_BASE_URL}/api/bom/items/7`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' } });
    await target.fetch(`${API_BASE_URL}/api/bom/tree`);
    const writeHeaders = new Headers(inner.mock.calls[0][1].headers);
    expect(writeHeaders.get('X-ERA-Request')).toBe('1');
    expect(writeHeaders.get('Content-Type')).toBe('application/json');
    expect(inner.mock.calls[1][1]).toEqual({});
  });
});

describe('role display', () => {
  beforeEach(() => {
    document.body.className = '';
    document.body.innerHTML = '<div class="api-status"><span id="status-text"></span></div>'
      + '<button id="btn-save">Save</button><a id="menu-item-settings">Settings</a>';
  });

  it('marks the body with the role and adds the hiding rules once', () => {
    applyRole('viewer');
    applyRole('editor');
    expect(document.body.classList.contains('era-role-editor')).toBe(true);
    expect(document.body.classList.contains('era-role-viewer')).toBe(false);
    const style = document.getElementById('era-role-style').textContent;
    expect(style).toContain('body.era-role-viewer');
    expect(style).toContain('#btn-save');
    expect(document.querySelectorAll('#era-role-style').length).toBe(1);
  });

  it('shows the signed-in user with escaping and a Sign out button', () => {
    const onSignOut = vi.fn();
    renderUserBadge({ name: '<b>Slava</b>', username: 'slava', role: 'admin' }, document, onSignOut);
    const badge = document.getElementById('era-user-badge');
    expect(badge.textContent).toContain('<b>Slava</b>');
    expect(badge.querySelector('b')).toBeNull();
    badge.querySelector('#btn-sign-out').click();
    expect(onSignOut).toHaveBeenCalled();
  });
});

describe('startAuth', () => {
  beforeEach(() => {
    document.body.className = '';
    document.body.innerHTML = '<div class="api-status"></div>';
  });

  it('does nothing visible when sign-in is off', async () => {
    window.fetch = vi.fn(async () => jsonResponse(200, { auth_mode: 'off', user: null }));
    const navigate = vi.fn();
    expect(await startAuth({ navigate })).toBeNull();
    expect(navigate).not.toHaveBeenCalled();
    expect(document.getElementById('era-user-badge')).toBeNull();
  });

  it('redirects to sign-in when on and nobody is signed in', async () => {
    window.fetch = vi.fn(async () => jsonResponse(200, { auth_mode: 'on', user: null }));
    const navigate = vi.fn();
    await startAuth({ navigate });
    expect(navigate).toHaveBeenCalledWith(loginUrl());
  });

  it('applies the role and shows the user when signed in', async () => {
    window.fetch = vi.fn(async () => jsonResponse(200, { auth_mode: 'on', user: { name: 'Slava', username: 'slava', role: 'viewer' } }));
    const user = await startAuth({ navigate: vi.fn() });
    expect(user.role).toBe('viewer');
    expect(document.body.classList.contains('era-role-viewer')).toBe(true);
    expect(document.getElementById('era-user-badge').textContent).toContain('Slava');
  });
});
