// WebSocket client for the hub (PROTOCOL.md).
//  - URL: wss://<host>/ws?token=<token>  (ws:// only if the page itself is plain http, e.g. local tests)
//  - on open: send `hello {w, h, ua}`, reset the backoff
//  - `ping {t}` every 10 s; if no `pong` for 25 s the socket is treated as dead and reopened
//  - reconnect with exponential backoff: 1, 2, 4, 8, 10, 10 … s

const PING_MS = 10_000;
const PONG_TIMEOUT_MS = 25_000;
const BACKOFF_MIN_MS = 1_000;
const BACKOFF_MAX_MS = 10_000;

export class HubSocket {
  constructor({ token, hello, onMessage, onStatus }) {
    this.token = token;
    this.hello = hello;                 // () => hello payload (without type)
    this.onMessage = onMessage;         // (msg) => void
    this.onStatus = onStatus;           // ('connecting' | 'open' | 'closed') => void
    this.backoff = BACKOFF_MIN_MS;
    this.ws = null;
    this.lastPong = 0;
    window.addEventListener('online', () => this.reconnectNow());
    document.addEventListener('visibilitychange', () => {
      // iOS freezes background pages; on return, check the socket straight away
      if (!document.hidden && (!this.ws || this.ws.readyState > 1 || Date.now() - this.lastPong > PONG_TIMEOUT_MS)) {
        this.reconnectNow();
      }
    });
  }

  url() {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    return `${proto}://${location.host}/ws?token=${encodeURIComponent(this.token || '')}`;
  }

  connect() {
    clearTimeout(this.retryT);
    this.onStatus?.('connecting');
    let ws;
    try { ws = new WebSocket(this.url()); }
    catch (e) { console.warn('[face] ws create failed', e); return this.scheduleRetry(); }
    this.ws = ws;

    ws.onopen = () => {
      if (ws !== this.ws) return;
      this.backoff = BACKOFF_MIN_MS;
      this.lastPong = Date.now();
      this.onStatus?.('open');
      this.send({ type: 'hello', ...this.hello() });
      clearInterval(this.pingT);
      this.pingT = setInterval(() => this.tick(), PING_MS);
    };
    ws.onmessage = (ev) => {
      if (ws !== this.ws) return;
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return console.warn('[face] bad frame', ev.data); }
      if (!msg || typeof msg.type !== 'string') return;
      if (msg.type === 'pong') { this.lastPong = Date.now(); return; }
      this.lastPong = Date.now();       // any traffic proves the link is alive
      this.onMessage?.(msg);
    };
    ws.onclose = () => {
      if (ws !== this.ws) return;
      this.cleanup();
      this.onStatus?.('closed');
      this.scheduleRetry();
    };
    ws.onerror = () => { /* onclose follows */ };
  }

  tick() {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    if (Date.now() - this.lastPong > PONG_TIMEOUT_MS) {
      console.warn('[face] no pong, reconnecting');
      return this.reconnectNow();
    }
    this.send({ type: 'ping', t: Date.now() });
  }

  send(obj) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(obj));
      return true;
    }
    return false;
  }

  cleanup() {
    clearInterval(this.pingT);
  }

  scheduleRetry() {
    clearTimeout(this.retryT);
    const wait = this.backoff * (0.85 + Math.random() * 0.3);     // a little jitter
    this.backoff = Math.min(BACKOFF_MAX_MS, this.backoff * 2);
    this.retryT = setTimeout(() => this.connect(), wait);
  }

  reconnectNow() {
    const old = this.ws;
    this.ws = null;
    this.cleanup();
    if (old) { try { old.close(); } catch { /* ignore */ } }
    this.backoff = BACKOFF_MIN_MS;
    this.onStatus?.('closed');
    this.connect();
  }
}
