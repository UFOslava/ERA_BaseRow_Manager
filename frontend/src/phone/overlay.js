// Full-screen phone overlays (gallery, instruction cards, scanner, filter sheet).
// Each open overlay adds a history entry, so the phone's Back button closes it
// instead of leaving the page.

const stack = [];
let listening = false;

function onPopState() {
  const top = stack.pop();
  if (top) top.close(true);
}

// Show el (an element already in the document); returns close().
export function openOverlay(el, { onClose } = {}) {
  if (!listening) {
    window.addEventListener('popstate', onPopState);
    listening = true;
  }
  el.hidden = false;
  document.documentElement.classList.add('ph-overlay-open');
  const entry = {
    el,
    closed: false,
    close(fromHistory = false) {
      if (entry.closed) return;
      entry.closed = true;
      el.hidden = true;
      const i = stack.indexOf(entry);
      if (i >= 0) stack.splice(i, 1);
      if (stack.length === 0) document.documentElement.classList.remove('ph-overlay-open');
      if (onClose) onClose();
      if (!fromHistory && history.state && history.state.phOverlay) history.back();
    },
  };
  stack.push(entry);
  try { history.pushState({ phOverlay: true }, '', window.location.href); } catch { /* sandboxed */ }
  return () => entry.close(false);
}

// keepHistory: close without stepping back through history (the caller replaces the entry).
export function closeAllOverlays({ keepHistory = false } = {}) {
  [...stack].reverse().forEach(e => e.close(keepHistory));
}
