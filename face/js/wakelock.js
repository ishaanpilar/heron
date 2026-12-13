// Screen Wake Lock: keep the phone screen on while the face is visible.
// Needs a secure context (the hub serves HTTPS). Support in iOS Home Screen web apps depends on the
// iOS version; the fallback is Settings > Display & Brightness > Auto-Lock > Never (see README).

export class WakeLock {
  constructor() {
    this.lock = null;
    this.supported = 'wakeLock' in navigator;
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') this.acquire();
    });
    // some browsers only grant it after a user gesture: retry on every tap until it holds
    window.addEventListener('pointerup', () => { if (!this.lock) this.acquire(); }, { capture: true });
  }

  async acquire() {
    if (!this.supported || this.lock || document.visibilityState !== 'visible') return;
    try {
      this.lock = await navigator.wakeLock.request('screen');
      this.lock.addEventListener('release', () => { this.lock = null; });
    } catch (e) {
      this.lock = null;
      console.info('[face] wake lock not granted:', e?.name || e);
    }
  }
}
