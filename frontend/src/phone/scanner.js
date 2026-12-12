// Camera scanner for QR codes and barcodes.
// Chrome on Android has a built-in BarcodeDetector; Safari on iPhone does not, so the free
// barcode-detector ponyfill (zxing-cpp in WebAssembly, MIT) is loaded on first use. Its .wasm
// file is bundled with the app, so scanning never calls a CDN.
import { escapeHtml } from '../escape.js';
import { openOverlay } from './overlay.js';

const FORMATS = ['qr_code', 'data_matrix', 'code_128', 'code_39', 'ean_13'];
let detectorPromise = null;

async function makeDetector() {
  if (typeof window !== 'undefined' && 'BarcodeDetector' in window) {
    try {
      const supported = await window.BarcodeDetector.getSupportedFormats();
      if (supported.includes('qr_code')) {
        return new window.BarcodeDetector({ formats: FORMATS.filter(f => supported.includes(f)) });
      }
    } catch { /* fall through to the ponyfill */ }
  }
  const [{ BarcodeDetector, setZXingModuleOverrides }, { default: wasmUrl }] = await Promise.all([
    import('barcode-detector/ponyfill'),
    import('zxing-wasm/reader/zxing_reader.wasm?url'),
  ]);
  setZXingModuleOverrides({
    locateFile: (path, prefix) => (path.endsWith('.wasm') ? wasmUrl : prefix + path),
  });
  return new BarcodeDetector({ formats: FORMATS });
}

export function getDetector() {
  if (!detectorPromise) detectorPromise = makeDetector().catch(err => { detectorPromise = null; throw err; });
  return detectorPromise;
}

let root = null;

function ensureRoot() {
  if (root && document.body.contains(root)) return root;
  root = document.createElement('div');
  root.id = 'ph-scanner';
  root.className = 'ph-scanner';
  root.hidden = true;
  root.setAttribute('role', 'dialog');
  root.setAttribute('aria-label', 'Scan a code');
  root.innerHTML = `
    <video class="ph-scan-video" playsinline muted></video>
    <div class="ph-scan-frame" aria-hidden="true"></div>
    <div class="ph-scan-top">
      <span class="ph-scan-msg">Point the camera at an ERA sticker</span>
      <button type="button" class="ph-icon-btn ph-scan-close" aria-label="Close"><i class="fa-solid fa-xmark"></i></button>
    </div>`;
  document.body.appendChild(root);
  return root;
}

function cameraError(err) {
  if (!window.isSecureContext) return 'The camera needs the secure (https) address of the BOM Tool.';
  if (err && err.name === 'NotAllowedError') return 'Camera access was refused. Allow the camera for this site in the browser settings.';
  if (err && err.name === 'NotFoundError') return 'No camera found on this device.';
  return `Could not start the camera: ${err && err.message ? err.message : err}`;
}

// Opens the camera; calls onResult(text) once with the first code read, then closes.
export async function openScanner(onResult) {
  const el = ensureRoot();
  const video = el.querySelector('video');
  const msg = el.querySelector('.ph-scan-msg');
  msg.textContent = 'Starting the camera…';
  let stream = null;
  let timer = null;
  let done = false;

  const stop = () => {
    done = true;
    if (timer) clearTimeout(timer);
    if (stream) stream.getTracks().forEach(t => t.stop());
    video.srcObject = null;
  };
  const close = openOverlay(el, { onClose: stop });
  el.querySelector('.ph-scan-close').onclick = close;

  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw Object.assign(new Error('no camera API'), { name: 'NotSupportedError' });
    const [detector, media] = await Promise.all([
      getDetector(),
      navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false }),
    ]);
    stream = media;
    if (done) { stop(); return; }
    video.srcObject = stream;
    await video.play();
    msg.textContent = 'Point the camera at an ERA sticker';

    const tick = async () => {
      if (done) return;
      try {
        if (video.readyState >= 2) {
          const codes = await detector.detect(video);
          const hit = codes.find(c => c && c.rawValue);
          if (hit && !done) {
            if (navigator.vibrate) navigator.vibrate(60);
            close();
            onResult(hit.rawValue);
            return;
          }
        }
      } catch { /* a frame that cannot be read; try the next one */ }
      timer = setTimeout(tick, 200);
    };
    tick();
  } catch (err) {
    stop();
    msg.innerHTML = escapeHtml(cameraError(err));
  }
}
