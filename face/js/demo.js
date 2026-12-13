// Demo mode (?demo=1): no socket. Feeds scripted PROTOCOL.md messages through the same handle(msg)
// the socket uses, so it exercises the real code paths in a desktop browser.
//
// Keys (desktop): 1–8 expressions, n/h/l notify normal/high/low, d dismiss newest, o cycle orientation,
//                 s speak, z sleep state toggle, arrows look, space pause/resume the script.
// Console: face.handle({type:'notify', id:'x', source:'test', title:'Hi', priority:'high'})

import { EXPRESSIONS } from './face.js';

const SAMPLES = [
  { source: 'calendar', icon: '📅', title: 'Standup in 5 minutes', body: 'Zoom · Platform team', priority: 'normal' },
  { source: 'claude code', icon: '✳️', title: 'Build finished', body: 'All 214 tests passed in 38 s.', priority: 'low' },
  { source: 'messages', icon: '💬', title: 'Mum', body: 'Are you coming for dinner on Sunday? Bring the good bread please.', priority: 'normal' },
  { source: 'hub', icon: '🌡️', title: 'Elbow servo is warm', body: '58 °C. Folding to sleep to let it cool.', priority: 'high', ttl_s: 9 },
  { source: 'timer', icon: '⏲️', title: 'Tea is ready', body: '', priority: 'high' },
  { source: 'github', icon: '', title: 'PR #12 approved', body: 'face: first animated build', priority: 'low' },
];

const LINES = [
  'Hello! I am awake, and I am watching your desk very attentively.',
  'Hmm. Let me think about that for a second.',
  'Your next meeting starts in five minutes. Want me to remind you again?',
];

export function startDemo(handle, ctx) {
  let n = 0;
  let paused = false;
  const orients = ['portrait', 'landscape_left', 'landscape_right'];
  let oi = 0;
  const notify = (over = {}) => {
    const s = { ...SAMPLES[n % SAMPLES.length], ...over };
    handle({ type: 'notify', id: `demo-${++n}`, ttl_s: 10, ...s });
    // what hub/behaviour.py does: alert for high, surprised for normal, back to neutral later
    if (s.priority !== 'low') {
      handle({ type: 'face', expression: s.priority === 'high' ? 'alert' : 'surprised' });
      setTimeout(() => handle({ type: 'face', expression: 'neutral' }), 2200);
    }
  };

  // a scripted loop of ~70 s that shows everything once
  const script = [
    [2000, () => handle({ type: 'face', expression: 'neutral', look: { x: 0, y: 0 } })],
    [3000, () => handle({ type: 'face', expression: 'happy' })],
    [3500, () => handle({ type: 'face', expression: 'listening' })],
    [3500, () => handle({ type: 'face', expression: 'thinking' })],
    [3500, () => { handle({ type: 'face', expression: 'neutral' }); handle({ type: 'speak', text: LINES[n % LINES.length] }); }],
    [5000, () => notify()],
    [3000, () => notify()],
    [3500, () => handle({ type: 'face', expression: 'neutral', look: { x: 0.6, y: 0.1 } })],
    [2000, () => handle({ type: 'face', expression: 'neutral', look: { x: -0.6, y: -0.2 } })],
    [2000, () => handle({ type: 'face', expression: 'neutral', look: { x: 0, y: 0 } })],
    [2500, () => handle({ type: 'orientation', value: orients[++oi % 3] })],
    [3000, () => handle({ type: 'face', expression: 'happy' })],
    [2500, () => notify({ priority: 'high' })],
    [4000, () => handle({ type: 'face', expression: 'sad', look: { x: 0, y: 0 } })],
    [3500, () => handle({ type: 'face', expression: 'surprised' })],
    [2500, () => handle({ type: 'face', expression: 'alert' })],
    [3000, () => handle({ type: 'orientation', value: orients[++oi % 3] })],
    [2500, () => { handle({ type: 'face', expression: 'neutral' }); handle({ type: 'speak', text: LINES[(n + 1) % LINES.length] }); }],
    [5000, () => { handle({ type: 'state', sleeping: true, text: 'asleep · tap to wake' }); handle({ type: 'face', expression: 'sleeping' }); }],
    [9000, () => { handle({ type: 'state', sleeping: false }); handle({ type: 'face', expression: 'happy' }); }],
    [3000, () => handle({ type: 'orientation', value: orients[(oi = 0)] })],
  ];
  let i = 0;
  const step = () => {
    if (!paused) { script[i % script.length][1](); i++; }
    setTimeout(step, script[i % script.length][0]);
  };
  if (ctx.auto) setTimeout(step, 600);

  let look = { x: 0, y: 0 };
  window.addEventListener('keydown', (e) => {
    const k = e.key;
    if (k >= '1' && k <= '8') handle({ type: 'face', expression: EXPRESSIONS[+k - 1], look });
    else if (k === 'n') notify({ priority: 'normal' });
    else if (k === 'h') notify({ priority: 'high' });
    else if (k === 'l') notify({ priority: 'low' });
    else if (k === 'd') { const id = ctx.newestCardId(); if (id) handle({ type: 'dismiss', id }); }
    else if (k === 'o') handle({ type: 'orientation', value: orients[++oi % 3] });
    else if (k === 's') handle({ type: 'speak', text: LINES[Math.floor(Math.random() * LINES.length)] });
    else if (k === 'z') {
      const asleep = !ctx.isAsleep();
      handle({ type: 'state', sleeping: asleep, text: asleep ? 'asleep' : '' });
      handle({ type: 'face', expression: asleep ? 'sleeping' : 'neutral' });
    }
    else if (k.startsWith('Arrow')) {
      const d = 0.25;
      if (k === 'ArrowLeft') look.x = Math.max(-1, look.x - d);
      if (k === 'ArrowRight') look.x = Math.min(1, look.x + d);
      if (k === 'ArrowUp') look.y = Math.min(1, look.y + d);
      if (k === 'ArrowDown') look.y = Math.max(-1, look.y - d);
      handle({ type: 'face', expression: ctx.expression(), look: { ...look } });
    }
    else if (k === ' ') { paused = !paused; console.info('[face demo]', paused ? 'paused' : 'running'); }
  });
}
