// Boot + message dispatch. Every hub message (or demo message) goes through handle(msg).
//
// Live mode:  https://<mac>.local:8443/?token=XXXX   (token is saved to localStorage)
// Demo mode:  …/?demo=1          (no socket; scripted loop + keyboard, see demo.js)
//             …/?demo=1&auto=0   (keyboard / console only)

import { Face } from './face.js';
import { Cards } from './cards.js';
import { Layout } from './layout.js';
import { HubSocket } from './socket.js';
import { WakeLock } from './wakelock.js';

const params = new URLSearchParams(location.search);
const DEMO = params.has('demo') && params.get('demo') !== '0';

const $ = (s) => document.querySelector(s);
const stage = $('#stage');
const statusEl = $('#status');
const connEl = $('#conn');

let stateSleeping = false;
let socket = null;

// ---------- token ----------
// NB: a Home Screen web app has its own storage, separate from Safari's. Open the page in Safari WITH
// ?token=… and add it to the Home Screen from there: iOS keeps the full URL (query included) as the
// launch URL because the manifest has no start_url. The token is never stripped from the URL.
function getToken() {
  const fromUrl = params.get('token');
  try {
    if (fromUrl) { localStorage.setItem('face.token', fromUrl); return fromUrl; }
    return localStorage.getItem('face.token') || '';
  } catch { return fromUrl || ''; }
}

// ---------- parts ----------

const face = new Face($('#face'), {
  onExpression(name) {
    for (const c of [...stage.classList]) if (c.startsWith('x-')) stage.classList.remove(c);
    stage.classList.add('x-' + name);
    updateAsleep();
  },
});
stage.classList.add('x-neutral');

const layout = new Layout(stage, (info) => face.setLayout(info));

const cards = new Cards($('#cards'), {
  onTap(id, ev) {
    const p = layout.toContent(ev.clientX, ev.clientY);
    send({ type: 'tap', x: p.x, y: p.y, card_id: id });
  },
  onChange(count) {
    stage.classList.toggle('has-cards', count > 0);
  },
});

new WakeLock().acquire();

// where the cards sit, as a gaze direction (+y up): top-centre in portrait, top-right in landscape
function cardGaze() {
  return layout.orientation === 'portrait' ? { x: 0, y: 0.8 } : { x: 0.75, y: 0.45 };
}

function updateAsleep() {
  stage.classList.toggle('asleep', stateSleeping || face.expression === 'sleeping');
}

function setStatus(text) {
  statusEl.textContent = text || '';
  statusEl.classList.toggle('show', !!text);
}

function send(obj) {
  if (DEMO) { console.debug('[face → hub]', obj); return; }
  socket?.send(obj);
}

// ---------- the message handler (PROTOCOL.md, hub → face) ----------

function handle(msg) {
  if (!msg || typeof msg !== 'object') return;
  switch (msg.type) {
    case 'face':
      face.setExpression(msg.expression, msg.look);
      break;

    case 'notify': {
      const r = cards.notify(msg);
      stale.delete(r.id);
      if (r.isNew) {
        // only a glance (and a small perk); the hub owns the expression change
        const g = cardGaze();
        face.glance(g.x, g.y, r.priority === 'high' ? 1800 : 1300);
        face.perk(r.priority === 'high' ? 1 : r.priority === 'normal' ? 0.6 : 0.3);
      }
      break;
    }

    case 'dismiss':
      cards.dismiss(msg.id);
      break;

    case 'orientation':
      layout.setOrientation(msg.value);
      break;

    case 'state':
      stateSleeping = !!msg.sleeping;
      if (stateSleeping && face.expression !== 'sleeping') face.setExpression('sleeping');
      if (!stateSleeping && face.expression === 'sleeping') face.setExpression('neutral');
      updateAsleep();
      if ('text' in msg) setStatus(msg.text);
      break;

    case 'speak':
      // phase 4 will play audio_url and drive the mouth from its amplitude; for now: text length
      face.speak(msg.text);
      break;

    case 'mouth':
      // real audio playing on the Mac (PROTOCOL.md "Proposed: voice")
      face.mouthLevel(msg.level);
      break;

    case 'pong':
      break;

    // Tolerated, not in PROTOCOL.md: a single bundled sync reply {type:'hello'|'sync', face?, orientation?, cards?, state?}
    case 'hello':
    case 'sync':
      if (msg.orientation) handle({ type: 'orientation', value: msg.orientation.value ?? msg.orientation });
      if (msg.state) handle({ type: 'state', ...msg.state });
      if (msg.face) handle({ type: 'face', ...msg.face });
      if (Array.isArray(msg.cards)) for (const c of msg.cards) handle({ type: 'notify', ...c });
      break;

    default:
      console.debug('[face] ignored message', msg);
  }
}

// ---------- taps on the face ----------

stage.addEventListener('pointerup', (ev) => {
  const p = layout.toContent(ev.clientX, ev.clientY);
  send({ type: 'tap', x: p.x, y: p.y });
  if (face.expression !== 'sleeping') face.perk(0.5);
  if (DEMO) {              // what hub/behaviour.py does on a tap
    handle({ type: 'state', sleeping: false, text: '' });
    handle({ type: 'face', expression: 'happy' });
    clearTimeout(handle._tapT);
    handle._tapT = setTimeout(() => handle({ type: 'face', expression: 'neutral' }), 2500);
  }
});
// no pinch / double-tap zoom, no context menu
for (const t of ['gesturestart', 'gesturechange', 'dblclick', 'contextmenu']) {
  document.addEventListener(t, (e) => e.preventDefault(), { passive: false });
}
document.addEventListener('touchmove', (e) => e.preventDefault(), { passive: false });

// ---------- connection indicator ----------

let offlineT = null;
function setConn(status) {
  if (status === 'open') {
    clearTimeout(offlineT);
    offlineT = null;
    connEl.classList.add('hidden');
    stage.classList.remove('offline');
    face.setDrowsy(false);
    return;
  }
  // not connected: show the indicator once that has lasted 2 s (a quick reconnect doesn't flash it).
  // Retries ('connecting') don't restart the countdown.
  if (offlineT || stage.classList.contains('offline')) return;
  offlineT = setTimeout(() => {
    offlineT = null;
    connEl.querySelector('span').textContent = socket?.token ? 'offline' : 'offline · no token';
    connEl.classList.remove('hidden');
    stage.classList.add('offline');
    face.setDrowsy(true);
  }, 2000);
}

// After a (re)connect the hub re-sends its active cards. Cards it doesn't re-send within 3 s are gone.
let stale = new Set();
function markCardsStale() {
  stale = new Set(cards.items.keys());
  setTimeout(() => { for (const id of stale) cards.dismiss(id); stale.clear(); }, 3000);
}

// ---------- start ----------

window.face = { handle, face, cards, layout, send };

if (DEMO) {
  connEl.classList.remove('hidden');
  connEl.classList.add('demo');
  connEl.querySelector('span').textContent = 'demo';
  const { startDemo } = await import('./demo.js');
  startDemo(handle, {
    auto: params.get('auto') !== '0',
    newestCardId: () => cards.root.querySelector('.card:not(.leaving)')?.dataset.id,
    isAsleep: () => stage.classList.contains('asleep'),
    expression: () => face.expression,
  });
} else {
  socket = new HubSocket({
    token: getToken(),
    hello: () => ({ w: window.innerWidth, h: window.innerHeight, ua: navigator.userAgent }),
    onMessage: handle,
    onStatus: (s) => {
      if (s === 'open') markCardsStale();
      setConn(s);
    },
  });
  socket.connect();
}
