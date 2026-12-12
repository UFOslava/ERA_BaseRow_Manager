// Phone photo gallery: full screen over a dimmed page, swipe between photos,
// double-tap to zoom (the browser's own pinch zoom works too), swipe down or tap the dark
// area to close.
import { escapeHtml } from '../escape.js';
import { openOverlay } from './overlay.js';

let root = null;

function ensureRoot() {
  if (root && document.body.contains(root)) return root;
  root = document.createElement('div');
  root.id = 'ph-gallery';
  root.className = 'ph-gallery';
  root.hidden = true;
  root.setAttribute('role', 'dialog');
  root.setAttribute('aria-label', 'Photos');
  root.innerHTML = `
    <div class="ph-gallery-top">
      <span class="ph-gallery-count"></span>
      <button type="button" class="ph-icon-btn ph-gallery-close" aria-label="Close"><i class="fa-solid fa-xmark"></i></button>
    </div>
    <div class="ph-gallery-track"></div>`;
  document.body.appendChild(root);
  return root;
}

export function openGallery(images, startIndex = 0) {
  const list = (images || []).filter(i => i && i.url);
  if (list.length === 0) return null;
  const el = ensureRoot();
  const track = el.querySelector('.ph-gallery-track');
  const count = el.querySelector('.ph-gallery-count');
  track.innerHTML = list.map((img, i) => `
    <div class="ph-gallery-slide" data-index="${i}">
      <img src="${escapeHtml(img.url)}" alt="Photo ${i + 1} of ${list.length}" draggable="false">
    </div>`).join('');

  const current = () => Math.round(track.scrollLeft / Math.max(1, track.clientWidth));
  const showCount = () => { count.textContent = list.length > 1 ? `${current() + 1} of ${list.length}` : ''; };
  track.onscroll = showCount;

  const close = openOverlay(el, {
    onClose: () => {
      el.classList.remove('zoomed');
      track.innerHTML = '';
    },
  });
  el.querySelector('.ph-gallery-close').onclick = close;

  // Tap on the dark area (not the photo) closes; double tap on the photo zooms.
  let lastTap = 0;
  track.onclick = (e) => {
    const img = e.target.closest('img');
    if (!img) { close(); return; }
    const now = Date.now();
    if (now - lastTap < 300) {
      const slide = img.closest('.ph-gallery-slide');
      const zoomed = !el.classList.contains('zoomed');
      el.classList.toggle('zoomed', zoomed);
      track.querySelectorAll('.ph-gallery-slide').forEach(s => s.classList.toggle('zoomed', zoomed && s === slide));
      lastTap = 0;
    } else {
      lastTap = now;
    }
  };

  // Swipe down closes (when not zoomed).
  let start = null;
  track.ontouchstart = (e) => {
    const t = e.touches[0];
    start = e.touches.length === 1 ? { x: t.clientX, y: t.clientY } : null;
  };
  track.ontouchend = (e) => {
    if (!start || el.classList.contains('zoomed')) return;
    const t = e.changedTouches[0];
    const dy = t.clientY - start.y;
    const dx = Math.abs(t.clientX - start.x);
    if (dy > 90 && dx < 50) close();
    start = null;
  };

  requestAnimationFrame(() => {
    track.scrollLeft = Math.max(0, Math.min(startIndex, list.length - 1)) * track.clientWidth;
    showCount();
  });
  showCount();
  return close;
}
