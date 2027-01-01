// SPDX-License-Identifier: Apache-2.0
// The wires as a logic analyser: levels that were recorded, and under them what the devices have understood.

const WIRES = ['uio0', 'uio1', 'uio2', 'uio3', 'uio4', 'uio5', 'uio6', 'uio7', 'ui3', 'ui4', 'ui5', 'ui6', 'ui7',
  'uo0', 'uo1', 'uo4', 'uo5', 'uo6', 'uo7'];                 // as in chip.cpp
// For each protocol: its wires, and after which of them its notes go. The number is the row that ends.py gives them.
const LANES = {
  terminal: [['uo4', 'from the chip', 0], ['ui3', 'to the chip', 1]],
  strip: [['uo0', 'data', 0]],
  ethernet: [['uo0', 'send +', 0], ['uo1', 'send −'], ['ui5', 'receive', 2]],
  can: [['uio7', 'send'], ['ui4', 'bus', 0]],
  i2c: [['uio3', 'SCL'], ['uio2', 'SDA', 0]],
  host: [[null, 'host port', 0]],
};
const MHZ = 60, KEPT = 400_000, NOTES = 6000;                // clocks in a microsecond, moves and notes that are kept
const QUIET = 3000;                                          // clocks without a note that separate two messages
const SPANS = [0.5, 1, 2, 5, 10, 20, 50, 100, 200, 400, 1000, 2000, 5000, 10000, 20000];     // us

export class Scope {
  constructor(canvas, tip, changed) {
    Object.assign(this, {canvas, tip, changed});
    this.context = canvas.getContext('2d');
    this.parts = [];
    this.trigger = 'strip';
    this.span = 400 * MHZ;
    this.clear();
    this._listen();
    new ResizeObserver(() => requestAnimationFrame(() => this.draw())).observe(canvas);
  }

  clear() {
    this.times = new Float64Array(2 * KEPT);
    this.levels = new Uint32Array(2 * KEPT);
    this.count = this.now = this.start = 0;
    this.notes = {};
    this.bands = [];
    this.live = true;
    this.wanted = null;
  }

  add(view, notes, clock) {
    if (this.count + view.length / 2 > 2 * KEPT) {           // the older half goes
      const from = this.count - KEPT;
      this.times.copyWithin(0, from, this.count);
      this.levels.copyWithin(0, from, this.count);
      this.count = KEPT;
    }
    for (let i = Math.max(0, view.length - 2 * KEPT); i < view.length; i += 2) {
      this.times[this.count] = view[i];
      this.levels[this.count++] = view[i + 1];
    }
    for (const [part, row, start, end, text, colour] of notes) (this.notes[part] ??= []).push({row, start, end, text, colour});
    for (const list of Object.values(this.notes)) if (list.length > 2 * NOTES) list.splice(0, list.length - NOTES);
    this.now = clock;
    this._seek();
  }

  /** Shows the first note of a protocol from a clock on, as soon as it is there, and stays. */
  show(part, row, clock, why) { this.wanted = {part, row, clock, why}; }

  hold(start, span, why) {
    this.live = false;
    this.start = start;
    this.span = span;
    this.why = why;
    this.changed();
    this.draw();
  }

  follow() { this.live = true; this.wanted = null; this.why = ''; this._seek(); this.changed(); this.draw(); }

  _seek() {
    if (this.wanted) {
      const {part, row, clock, why} = this.wanted;
      const found = (this.notes[part] ?? []).filter(note => note.start >= clock);
      const answer = found.find(note => note.row === row);
      if (answer && this.now > answer.end + 2000) {
        const span = Math.max(60 * MHZ, 1.3 * (found.at(-1).end - found[0].start));
        this.wanted = null;
        this.hold(found[0].start - 0.08 * span, span, why);
      }
    }
    if (!this.live) return;
    // The start of the last message of the trigger that fits into the window. Without one, the last thing that happened.
    const list = this.notes[this.trigger] ?? [], margin = 0.04 * this.span;
    let found = null;
    for (let i = list.length - 1; i > 0 && list[i].start > this.now - 8 * this.span - 20 * QUIET; i--) {
      if (list[i].start - list[i - 1].end < QUIET) continue;
      found ??= list[i].start;
      if (list[i].start - margin + this.span <= this.now) { found = list[i].start; break; }
    }
    this.start = found === null ? this.now - this.span : found - margin;
  }

  setSpan(span, at = 0.5) {
    const low = SPANS[0] * MHZ, high = SPANS.at(-1) * MHZ, next = Math.min(high, Math.max(low, span));
    if (!this.live) this.start += (this.span - next) * at;
    this.span = next;
    this._seek();
    this.changed();
    this.draw();
  }

  step(direction) {
    const us = this.span / MHZ;
    const next = direction > 0 ? SPANS.find(s => s > us * 1.01) : SPANS.findLast(s => s < us * 0.99);
    if (next) this.setSpan(next * MHZ);
  }

  _listen() {
    const canvas = this.canvas;
    const move = clocks => this.hold(this.start + clocks, this.span, 'held');
    let grabbed = null;
    canvas.onpointerdown = event => { grabbed = event.clientX; canvas.setPointerCapture(event.pointerId); };
    canvas.onpointerup = canvas.onpointercancel = () => { grabbed = null; };
    canvas.onpointermove = event => {
      if (grabbed !== null && event.clientX !== grabbed) {
        move((grabbed - event.clientX) * this.scale);
        grabbed = event.clientX;
      }
      this._point(event);
    };
    canvas.onpointerleave = () => { this.tip.hidden = true; };
    canvas.addEventListener('wheel', event => {
      const sideways = Math.abs(event.deltaX) > Math.abs(event.deltaY);
      if (!sideways && !event.ctrlKey && !event.altKey) return;          // the page scrolls with the plain wheel
      event.preventDefault();
      if (sideways) move(event.deltaX * this.scale);
      else this.setSpan(this.span * Math.exp(event.deltaY / 150), (event.offsetX - this.left) / (this.width - this.left));
    }, {passive: false});
    canvas.onkeydown = event => {
      const keys = {ArrowLeft: () => move(-this.span / 8), ArrowRight: () => move(this.span / 8),
        '+': () => this.step(-1), '=': () => this.step(-1), '-': () => this.step(1)};
      if (!keys[event.key]) return;
      event.preventDefault();
      keys[event.key]();
    };
  }

  _point(event) {
    const clock = this.start + (event.offsetX - this.left) * this.scale;
    const lane = this.places?.find(place => event.offsetY >= place.top && event.offsetY < place.bottom);
    if (!lane || event.offsetX < this.left) { this.tip.hidden = true; return; }
    const note = (this.notes[lane.part] ?? []).findLast(note => note.row === lane.row && note.start <= clock && note.end >= clock);
    const box = lane.wire === null ? null : this._pulse(lane.wire, clock);
    this.tip.textContent = [`${(clock / MHZ).toFixed(2)} µs`, box && `level ${box.level} for ${(box.length / MHZ).toFixed(3)} µs`,
      note && note.text].filter(Boolean).join(' · ');
    this.tip.hidden = false;
    const x = Math.min(event.offsetX + 12, this.width - this.tip.offsetWidth - 4);
    this.tip.style.left = `${x}px`;
    this.tip.style.top = `${this.canvas.offsetTop + event.offsetY + 14}px`;
  }

  _index(clock) {                                            // the last move that is not after this clock
    let low = 0, high = this.count;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (this.times[middle] <= clock) low = middle + 1; else high = middle;
    }
    return low - 1;
  }

  _pulse(wire, clock) {
    let first = this._index(clock), last = first + 1;
    if (first < 0) return null;
    const level = this.levels[first] >> wire & 1;
    while (first > 0 && (this.levels[first - 1] >> wire & 1) === level) first--;
    while (last < this.count && (this.levels[last] >> wire & 1) === level) last++;
    return {level, length: (last < this.count ? this.times[last] : this.now) - this.times[first]};
  }

  draw() {
    const {canvas, context: c} = this, ratio = devicePixelRatio || 1;
    const width = canvas.clientWidth, height = canvas.clientHeight;
    if (!width) return;
    if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
    }
    c.setTransform(ratio, 0, 0, ratio, 0, 0);
    const style = getComputedStyle(document.documentElement), colour = name => style.getPropertyValue('--' + name);
    const ink = colour('ink'), dim = colour('dim'), line = colour('line'), surface = colour('surface'), soft = colour('soft');
    const left = this.left = width < 560 ? 74 : 124, scale = this.scale = this.span / (width - left);
    this.width = width;
    const x = clock => left + (clock - this.start) / scale;
    c.fillStyle = surface;
    c.fillRect(0, 0, width, height);
    c.font = '11px system-ui, sans-serif';
    c.textBaseline = 'middle';

    const lanes = [...this.parts, 'host'].flatMap(part => LANES[part].map(([wire, label, row], i) =>
      ({part, wire: wire && WIRES.indexOf(wire), name: wire, label, row, first: !i})));
    const ruler = 18, units = lanes.reduce((sum, lane) => sum + (lane.name ? 1 : 0) + (lane.row === undefined ? 0 : 0.85), 0);
    const unit = Math.min(30, (height - ruler - 6 * (this.parts.length + 1)) / units);

    for (const {start, end} of this.bands) {                 // the loads
      c.fillStyle = soft;
      c.fillRect(Math.max(left, x(start)), ruler, Math.max(1, x(end) - Math.max(left, x(start))), height);
    }
    this._ruler(c, x, left, width, height, dim, line);
    this.places = [];
    let y = ruler;
    const from = Math.max(0, this._index(this.start)), to = this._index(this.start + this.span);
    for (const lane of lanes) {
      const paint = colour(lane.part), top = y;
      if (lane.first) {
        c.strokeStyle = line;
        c.beginPath(); c.moveTo(0, y + 2.5); c.lineTo(width, y + 2.5); c.stroke();
        y += 6;
      }
      if (lane.name) {
        c.fillStyle = paint;
        c.fillRect(0, y, 4, unit);
        c.fillStyle = ink;
        c.fillText(lane.name, 12, y + unit / 2);
        if (left > 100) { c.fillStyle = dim; c.fillText(lane.label, 44, y + unit / 2); }
        this._wave(c, lane.wire, x, from, to, y + 3, y + unit - 3, paint, left, width);
        y += unit;
      }
      if (lane.row !== undefined) {
        const high = unit * 0.85;
        if (!lane.name) {
          c.fillStyle = paint; c.fillRect(0, y, 4, high);
          c.fillStyle = ink; c.fillText(lane.label, 12, y + high / 2);
        } else { c.fillStyle = paint; c.fillRect(0, y, 4, high); }
        this._notes(c, lane, x, y + 1, high - 3, paint, {ink, surface, bad: colour('bad')}, left, width);
        y += high;
      }
      this.places.push({...lane, top, bottom: y});
    }
  }

  _ruler(c, x, left, width, height, dim, line) {
    const wanted = this.span / MHZ / ((width - left) / 90);
    const size = 10 ** Math.floor(Math.log10(wanted)), step = [1, 2, 5, 10].find(n => n * size >= wanted) * size;
    c.strokeStyle = line;
    c.fillStyle = dim;
    const zero = this.start;
    for (let us = 0; us <= this.span / MHZ; us += step) {
      const at = Math.round(x(zero + us * MHZ)) + 0.5;
      c.beginPath(); c.moveTo(at, 14); c.lineTo(at, height); c.stroke();
      const text = us >= 1000 ? `${+(us / 1000).toFixed(2)} ms` : `${+us.toFixed(2)} µs`;
      if (at + 44 < width) c.fillText(us ? '+' + text : text, at + 3, 9);
    }
  }

  _wave(c, wire, x, from, to, high, low, paint, left, width) {
    c.strokeStyle = paint;
    c.lineWidth = 1.5;
    c.beginPath();
    let level = this.levels[from] >> wire & 1, column = Math.max(left, x(this.times[0] ?? 0));
    const end = Math.min(width, x(this.now)), height = value => value ? high : low;
    for (let i = from + 1; i <= to; i++) {
      const next = this.levels[i] >> wire & 1;
      if (next === level) continue;
      const at = Math.max(left, x(this.times[i]));
      if (at - column >= 0.5 || i === from + 1) {            // many moves in one column: the first one draws it
        c.moveTo(column, height(level));
        c.lineTo(at, height(level));
        c.lineTo(at, height(next));
        column = at;
      }
      level = next;
    }
    c.moveTo(column, height(level));
    if (end > column) c.lineTo(end, height(level));
    c.stroke();
    c.lineWidth = 1;
  }

  _notes(c, lane, x, y, high, paint, {ink, surface, bad}, left, width) {
    const list = this.notes[lane.part] ?? [], last = this.start + this.span;
    c.save();
    c.beginPath(); c.rect(left, y - 1, width - left, high + 3); c.clip();
    for (let i = list.length - 1; i >= 0; i--) {
      const note = list[i];
      if (note.row !== lane.row || note.start > last) continue;
      if (note.end < this.start) { if (note.end < this.start - 2e6) break; continue; }
      const a = x(note.start), b = Math.max(a + 1.5, x(note.end) - 1);
      const wrong = note.colour === 'bad', own = note.colour.startsWith('#');
      c.fillStyle = own ? note.colour : surface;
      c.strokeStyle = wrong ? bad : note.colour === 'load' ? ink : paint;
      c.fillRect(a, y, b - a, high);
      c.strokeRect(a + 0.5, y + 0.5, Math.max(0, b - a - 1), high - 1);
      const inside = Math.min(b, width) - Math.max(a, left), middle = (Math.min(b, width) + Math.max(a, left)) / 2;
      c.font = '11px ui-monospace, Menlo, Consolas, monospace';
      if (c.measureText(note.text).width + 6 < inside) {
        c.textAlign = 'center';
        c.fillStyle = own ? contrast(note.colour) : wrong ? bad : ink;
        c.fillText(note.text, middle, y + high / 2 + 0.5);
        c.textAlign = 'left';
      }
      c.font = '11px system-ui, sans-serif';
    }
    c.restore();
  }
}

function contrast(hex) {
  const [r, g, b] = [1, 3, 5].map(at => parseInt(hex.slice(at, at + 2), 16));
  return 0.3 * r + 0.59 * g + 0.11 * b > 130 ? '#191919' : '#ffffff';
}
