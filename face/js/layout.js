// Layout: viewport size, orientation (CSS rotation of #stage) and safe-area insets.
//
// ORIENTATION CONVENTION (keep in sync with face/README.md and the motion side):
//   iOS rotation lock is ON, so the page always lays out in physical portrait. On an `orientation`
//   message we rotate #stage (the whole content frame) so it reads upright for the user.
//
//   portrait         phone upright, Dynamic Island at the top.                 #stage rotate(0deg)
//   landscape_left   phone turned 90° COUNTER-clockwise (as seen by the user
//                    looking at the screen): the phone's top edge / Dynamic
//                    Island points to the user's LEFT.                          #stage rotate(+90deg)
//   landscape_right  phone turned 90° CLOCKWISE: the top edge / Dynamic
//                    Island points to the user's RIGHT.                         #stage rotate(-90deg)
//
//   Why +90 for landscape_left: turning the phone CCW turns its pixels CCW with it, so the content
//   must be pre-rotated CW by 90° (CSS positive angles are clockwise) to end up upright.
//   (This matches UIDeviceOrientation.landscapeLeft, "home button on the right".)

export const ORIENTATIONS = ['portrait', 'landscape_left', 'landscape_right'];

export class Layout {
  constructor(stage, onChange) {
    this.stage = stage;
    this.onChange = onChange;           // (info) => void, after size / orientation changes
    this.orientation = 'portrait';
    this.insets = { t: 0, r: 0, b: 0, l: 0 };

    this.probe = document.createElement('div');
    this.probe.id = 'sa-probe';
    document.body.appendChild(this.probe);

    const re = () => this.measure();
    window.addEventListener('resize', re);
    window.addEventListener('orientationchange', () => setTimeout(re, 250));
    this.stage.classList.add('no-anim');
    this.measure();
    requestAnimationFrame(() => requestAnimationFrame(() => this.stage.classList.remove('no-anim')));
  }

  measure() {
    const root = document.documentElement.style;
    this.vw = window.innerWidth;
    this.vh = window.innerHeight;
    root.setProperty('--vw', this.vw + 'px');
    root.setProperty('--vh', this.vh + 'px');
    const cs = getComputedStyle(this.probe);
    this.insets = {
      t: parseFloat(cs.paddingTop) || 0,
      r: parseFloat(cs.paddingRight) || 0,
      b: parseFloat(cs.paddingBottom) || 0,
      l: parseFloat(cs.paddingLeft) || 0,
    };
    this.apply(false);
  }

  setOrientation(value) {
    if (!ORIENTATIONS.includes(value) || value === this.orientation) return false;
    this.orientation = value;
    this.apply(true);
    return true;
  }

  // Map the physical (portrait) safe-area insets into the content frame's edges.
  //   rotate(+90deg): content-left → physical top, content-top → physical right,
  //                   content-right → physical bottom, content-bottom → physical left.
  //   rotate(-90deg): content-left → physical bottom, content-top → physical left,
  //                   content-right → physical top, content-bottom → physical right.
  contentInsets() {
    const { t, r, b, l } = this.insets;
    switch (this.orientation) {
      case 'landscape_left':  return { t: r, r: b, b: l, l: t };
      case 'landscape_right': return { t: l, r: t, b: r, l: b };
      default:                return { t, r, b, l };
    }
  }

  apply(animated) {
    const s = this.stage;
    for (const o of ORIENTATIONS) s.classList.toggle('o-' + o, o === this.orientation);
    const ci = this.contentInsets();
    s.style.setProperty('--pad-t', ci.t + 'px');
    s.style.setProperty('--pad-r', ci.r + 'px');
    s.style.setProperty('--pad-b', ci.b + 'px');
    s.style.setProperty('--pad-l', ci.l + 'px');
    if (animated) {
      s.classList.add('rotating');
      clearTimeout(this._rotT);
      this._rotT = setTimeout(() => s.classList.remove('rotating'), 720);
    }
    this.onChange?.(this.info());
  }

  // Size of the content frame in CSS px (width/height swap in landscape).
  info() {
    const land = this.orientation !== 'portrait';
    return {
      orientation: this.orientation,
      w: land ? this.vh : this.vw,
      h: land ? this.vw : this.vh,
      insets: this.contentInsets(),
    };
  }

  // Convert a viewport (physical-portrait) point to normalized content-frame coordinates:
  // x 0..1 left→right and y 0..1 top→bottom as the user sees the upright content.
  toContent(clientX, clientY) {
    const px = clientX / this.vw, py = clientY / this.vh;
    let x, y;
    switch (this.orientation) {
      case 'landscape_left':  x = py;     y = 1 - px; break;   // content rotated +90°
      case 'landscape_right': x = 1 - py; y = px;     break;   // content rotated −90°
      default:                x = px;     y = py;
    }
    const c = (v) => Math.min(1, Math.max(0, Math.round(v * 1000) / 1000));
    return { x: c(x), y: c(y) };
  }
}
