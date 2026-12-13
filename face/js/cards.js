// Notification cards (PROTOCOL.md `notify` / `dismiss`).
//  - Keyed by id. A repeated id (e.g. the hub re-sending active cards after `hello`) updates the card in
//    place and restarts its ttl; it never duplicates.
//  - Every card keeps its own ttl timer. Newest is on top; only the newest 3 are visible. A 4th does not
//    delete the oldest: the oldest is hidden while its ttl keeps running, and shows again if a newer
//    card goes first.
//  - Tap on a card → onTap(id) (main sends `tap` with card_id) and the card is removed at once.
//    The hub's later `dismiss` for the same id is then a no-op. Unknown ids are ignored.

const MAX_VISIBLE = 3;
const PRIORITIES = ['low', 'normal', 'high'];

export class Cards {
  constructor(container, { onTap, onChange } = {}) {
    this.root = container;
    this.onTap = onTap;
    this.onChange = onChange;           // (count, newestCard|null) after any change
    this.items = new Map();             // id -> {msg, node, timer, added}
    this.seq = 0;
  }

  notify(msg) {
    const id = String(msg.id ?? `local-${Date.now()}-${++this.seq}`);
    const ttl = Number.isFinite(+msg.ttl_s) && +msg.ttl_s > 0 ? +msg.ttl_s : 12;
    const priority = PRIORITIES.includes(msg.priority) ? msg.priority : 'normal';
    let it = this.items.get(id);
    const isNew = !it;
    if (isNew) {
      it = { id, node: this.makeNode(id) };
      this.items.set(id, it);
    }
    it.msg = { ...msg, id, priority, ttl_s: ttl };
    it.added = ++this.seq;              // an update moves the card to the top
    this.fill(it);
    clearTimeout(it.timer);
    it.timer = setTimeout(() => this.dismiss(id), ttl * 1000);
    this.sync();
    return { id, isNew, priority };
  }

  dismiss(id) {
    const it = this.items.get(String(id));
    if (!it) return false;
    clearTimeout(it.timer);
    this.items.delete(it.id);
    const n = it.node;
    if (n.isConnected) {
      n.classList.add('leaving');
      n.addEventListener('animationend', () => { n.remove(); }, { once: true });
      setTimeout(() => n.remove(), 400);           // in case animationend never fires
    }
    this.sync();
    return true;
  }

  clear() { for (const id of [...this.items.keys()]) this.dismiss(id); }

  get count() { return this.items.size; }

  makeNode(id) {
    const n = document.createElement('div');
    n.className = 'card';
    n.dataset.id = id;
    n.innerHTML = '<div class="icon"></div><div class="meta"><div class="source"></div>' +
                  '<div class="title"></div><div class="body"></div></div><div class="ttl"></div>';
    n.addEventListener('pointerup', (ev) => {
      ev.stopPropagation();
      if (!this.items.has(id)) return;
      this.onTap?.(id, ev);
      this.dismiss(id);
    });
    n.addEventListener('pointerdown', (ev) => ev.stopPropagation());
    return n;
  }

  fill(it) {
    const { node: n, msg } = it;
    n.classList.remove('p-low', 'p-normal', 'p-high');
    n.classList.add('p-' + msg.priority);
    n.querySelector('.icon').textContent = msg.icon ? String(msg.icon) : '';
    n.querySelector('.source').textContent = msg.source ? String(msg.source) : '';
    n.querySelector('.title').textContent = msg.title ? String(msg.title) : '';
    n.querySelector('.body').textContent = msg.body ? String(msg.body) : '';
    // restart the ttl bar
    const bar = n.querySelector('.ttl');
    const fresh = bar.cloneNode(false);
    fresh.style.setProperty('--ttl', msg.ttl_s + 's');
    bar.replaceWith(fresh);
  }

  sync() {
    const order = [...this.items.values()].sort((a, b) => b.added - a.added);
    const visible = order.slice(0, MAX_VISIBLE);
    // remove hidden ones that are still in the DOM (not the leaving ones)
    for (const it of order.slice(MAX_VISIBLE)) if (it.node.isConnected) it.node.remove();
    // place visible ones newest-first, after any card that is animating out
    visible.forEach((it, i) => {
      const at = this.root.querySelectorAll('.card:not(.leaving)')[i];
      if (at !== it.node) this.root.insertBefore(it.node, at || null);
    });
    this.onChange?.(this.items.size, visible[0]?.msg || null);
  }
}
