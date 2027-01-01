// SPDX-License-Identifier: Apache-2.0
// The page: it asks the worker for everything and draws what comes back.
import {Scope} from './scope.js';

const $ = id => document.getElementById(id);
const TITLES = {terminal: 'UART terminal', strip: 'LED strip', ethernet: 'Ethernet', can: 'CAN', i2c: 'I2C sensor'};
const SLOT = ['strip', 'ethernet'];
const DRAW_MS = 250;                                 // in live mode, so that one can read it

// ---------------------------------------------------------------- the two workers
class Remote {
  constructor(file, heard) {
    this.waiting = new Map();
    this.last = 0;
    this.worker = new Worker(file, {type: 'module'});
    this.worker.onerror = event => broken(event.message || `${file} does not start`);
    this.worker.onmessage = ({data}) => {
      if (data.is !== 'answer') return heard(data);
      const {good, bad} = this.waiting.get(data.id);
      this.waiting.delete(data.id);
      if (data.error) bad(new Error(data.error)); else good(data.result);
    };
  }
  send(message) {
    return new Promise((good, bad) => {
      this.waiting.set(++this.last, {good, bad});
      this.worker.postMessage({id: this.last, ...message});
    });
  }
}
const chip = new Remote('worker.js', hear);
const ask = (action, value) => chip.send({action, value});
let compiler = null;
const compile = verilog => {
  compiler ??= new Remote('compile.js', data => say([['', data.text]]));
  return compiler.send({verilog});
};
function broken(text) {
  $('broken').textContent = `The page has stopped: ${text}`;
  $('broken').hidden = false;
}

// ---------------------------------------------------------------- state
let layout = [], clock = 0, booted = false, busy = false, paused = false, speed = 0, drawn = 0;
const sources = {}, drafts = {}, lines = {};         // from the worker, what one has written, line of each instruction
let part = 'terminal', file = 'program', wrong = [];
const scope = new Scope($('waves'), $('tip'), showScope);
const inChip = name => layout.some(entry => entry.name === name);

function hear(data) {
  if (data.is === 'broken') return broken(data.text);
  if (data.is === 'boot') return boot(data);
  clock = data.clock;
  scope.add(data.view, data.notes, clock);
  if (data.view.length && !window.quartet.firstWire) window.quartet.firstWire = performance.now() / 1000;
  if (data.speed) speed = speed ? speed * 0.95 + data.speed * 0.05 : data.speed;
  showDevices(data.state);
  if (data.check) showCheck(data.check);
  if (loaded?.show && clock > loaded.end + 0.35 * loaded.span) {
    loaded.show = false;
    scope.hold(loaded.start, loaded.span, 'held: the load is the shaded time');
  }
  window.quartet.faults = data.faults;
  if (data.failures) say([['error', `A device has stopped: ${data.failures.join('; ')}`]], true);
  at = data.at;
  const now = performance.now();
  if (now - drawn < DRAW_MS) return;
  drawn = now;
  showTime(data);
  if (scope.live) scope.draw();
}
let at = [];

async function boot({load, layout: fresh}) {
  scope.clear();
  for (const name of Object.keys(TITLES)) {
    sources[name] = await ask('source', name);
    drafts[name] ??= {program: sources[name].program, verilog: sources[name].verilog};
    lines[name] = await ask('lines', name);
  }
  layout = fresh;
  showLayout();
  select(part, file);
  say([['', `The chip has started. Its first load: ${load.words.toLocaleString('en')} words in ${load.ms.toFixed(2)} ms on the host port, with the clock of the port at 8 MHz.`],
    ['', 'Change something above and press Load. The other protocols go on meanwhile.']]);
  booted = true;
  setBusy(false);
}

// ---------------------------------------------------------------- what is in the chip
function showLayout() {
  scope.parts = layout.map(entry => entry.name);
  const trigger = $('trigger');
  trigger.replaceChildren(...layout.map(({name, title}) => new Option(title, name)));
  if (!inChip(scope.trigger)) scope.trigger = layout.find(entry => SLOT.includes(entry.name)).name;
  trigger.value = scope.trigger;
  for (const box of document.querySelectorAll('[data-part]')) {
    box.style.setProperty('--part', `var(--${box.dataset.part})`);
    box.hidden = !inChip(box.dataset.part);
  }
  const cells = [];
  for (const cluster of [0, 1]) {
    cells.push(element('div', 'name', `Cluster ${cluster}`));
    for (let thread = 0; thread < 4; thread++) {
      const entry = layout.find(one => one.cluster === cluster && one.thread === thread);
      const cell = element('div', entry ? 'cell' : 'cell free', entry ? entry.title.replace(' terminal', '') : 'free');
      const text = element('small', '', `T${thread}`);
      if (entry) {
        cell.style.setProperty('--part', `var(--${entry.name})`);
        cell.title = `Thread ${thread}: ${entry.title}, ${entry.what}. Pins ${entry.pins.join(' ')}`;
        text.dataset.at = 4 * cluster + thread;
        text.dataset.words = entry.program;
        text.title = 'The instruction where it is now, and how many its program has';
      }
      cell.append(text);
      cells.push(cell);
    }
    for (const unit of [0, 1]) {
      const entry = layout.find(one => one.cluster === cluster && one.unit === unit);
      const cell = element('div', entry ? 'cell unit' : 'cell unit free', '');
      const luts = element('span', 'luts');
      for (let i = 0; i < 16; i++) luts.append(element('span', entry && i < entry.luts ? 'used' : ''));
      const text = element('small', '', entry ? `LU${unit} · ${entry.luts}/16` : `LU${unit}`);
      text.prepend(luts);
      if (entry) cell.title = `Line unit ${unit}: ${entry.title}. Its eFPGA uses ${entry.luts} of 16 LUTs`;
      cell.append(entry ? entry.title : 'free', text);
      if (entry) cell.style.setProperty('--part', `var(--${entry.name})`);
      cells.push(cell);
    }
  }
  $('map').replaceChildren(...cells);
  document.querySelector('[data-step="replace"]').textContent =
    inChip('strip') ? 'Replace the LED strip with Ethernet' : 'Put the LED strip back';
  showTabs();
}

function element(tag, kind, text = '') {
  const made = document.createElement(tag);
  if (kind) made.className = kind;
  made.textContent = text;
  return made;
}

function showTime({at}) {
  $('clock').textContent = `${(clock / 60000).toFixed(3)} ms`;
  $('speed').textContent = speed ? `1/${Math.round(1 / speed).toLocaleString('en')} of the real chip` : '';
  for (const text of document.querySelectorAll('[data-at]')) {
    const index = +text.dataset.at, place = at[index] - 256 * (index % 4);
    text.textContent = `T${index % 4} · ${place}/${text.dataset.words}`;
  }
  showHere();
}

// ---------------------------------------------------------------- editor
function select(name, which = 'program') {
  part = name;
  file = drafts[name]?.[which] === undefined ? 'program' : which;
  wrong = [];
  showTabs();
  $('source').value = drafts[name]?.[file] ?? '';
  $('path').textContent = sources[name]?.[file + 'Name'] ?? '';
  paint();
  $('source').scrollTop = $('source').scrollLeft = 0;
}

function showTabs() {
  const tab = (text, current, away, chosen) => {
    const button = element('button', away ? 'away' : '', text);
    button.setAttribute('aria-current', current);
    button.onclick = chosen;
    return button;
  };
  $('parts').replaceChildren(...Object.keys(TITLES).map(name => {
    const button = tab(TITLES[name], name === part, !inChip(name), () => select(name));
    button.style.setProperty('--part', `var(--${name})`);
    if (!inChip(name)) button.title = 'Not in the chip now. Load puts it in the place of the other one';
    return button;
  }));
  const files = {program: 'Program of the thread', verilog: 'Verilog of the eFPGA'};
  $('files').replaceChildren(...Object.keys(files).filter(which => drafts[part]?.[which] !== undefined)
    .map(which => tab(files[which], which === file, false, () => select(part, which))));
  $('load').textContent = inChip(part) || !layout.length ? 'Load into the chip'
    : `Load in the place of ${TITLES[SLOT.find(inChip)]}`;
}

/** The text with its comments, its labels and the lines that are not as in the repository. */
function paint() {
  const text = $('source').value, mark = file === 'program' ? ';' : '//';
  const before = (sources[part]?.[file] ?? '').split('\n'), known = new Set(before), all = text.split('\n');
  const rows = all.map((row, i) => {
    const from = row.indexOf(mark), code = from < 0 ? row : row.slice(0, from);
    const label = file === 'program' && code.match(/^\w+:/);
    const made = element(before.length === all.length ? (row === before[i] ? 'span' : 'mark') : known.has(row) ? 'span' : 'mark', '');
    if (label) made.append(element('b', '', label[0]));
    made.append(label ? code.slice(label[0].length) : code);
    if (from >= 0) made.append(element('i', '', row.slice(from)));
    return [made, '\n'];
  });
  $('paint').replaceChildren(...rows.flat());
  $('gutter').replaceChildren(...all.flatMap((_, i) => [element('span', wrong.includes(i + 1) ? 'wrong' : '', String(i + 1)), '\n']));
  scrolled();
  showHere();
}

function scrolled() {
  $('paint').scrollTop = $('gutter').scrollTop = $('source').scrollTop;
  $('paint').scrollLeft = $('source').scrollLeft;
}

/** Marks the line where the thread is, if the text is the one in the chip. */
function showHere() {
  for (const old of $('gutter').querySelectorAll('.here')) old.className = '';
  const entry = layout.find(one => one.name === part);
  if (!entry || file !== 'program' || drafts[part].program !== sources[part].loaded && drafts[part].program !== sources[part].program) return;
  const index = 4 * entry.cluster + entry.thread, line = lines[part]?.[at[index] - 256 * entry.thread];
  const row = line && $('gutter').querySelectorAll('span')[line - 1];
  if (row && !row.className) row.className = 'here';
}

function reveal(line) {
  $('source').scrollTop = Math.max(0, (line - 6) * 17);
  scrolled();
}

// ---------------------------------------------------------------- loads
function say(rows, more = false) {
  const made = rows.map(([kind, text, label, action]) => {
    const row = element('p', kind, text);
    if (label) row.append(' ', Object.assign(element('button', '', label), {onclick: action}));
    return row;
  });
  if (more) $('result').append(...made); else $('result').replaceChildren(...made);
  $('result').scrollTop = $('result').scrollHeight;
}

function setBusy(on) {
  busy = on;
  for (const button of document.querySelectorAll('#steps button, .actions button')) button.disabled = on;
}

/** Loads the drafts of a protocol. Compiles the Verilog first if nobody has done it. Returns true if the chip has it.
    note: what to say first. text: typed on the terminal a moment before, so that it crosses the chip during the load. */
async function load(name, note = [], text = undefined) {
  if (busy || !booted) return false;
  setBusy(true);
  try {
    const {program, verilog} = drafts[name];
    let result = await ask('load', {name, program, verilog, text}), compiled = null;
    if (result.compile !== undefined) {
      compiled = await compile(verilog);
      if (compiled.errors) return showErrors(name, 'verilog', compiled.errors, note);
      await ask('words', {verilog, image: compiled});
      result = await ask('load', {name, program, verilog, text});
    }
    if (result.errors) return showErrors(name, 'program', result.errors, note);
    sources[name].loaded = program;
    lines[name] = result.lines;
    layout = result.layout;
    wrong = [];
    showLayout();
    if (name === part) paint();
    const rows = [...note];
    if (paused) {                                      // the new program has to run, and the others to be compared
      setPaused(false);
      rows.push(['', 'The chip was paused. Now it goes on.']);
    }
    if (compiled) rows.push(['', `Verilog compiled in ${(compiled.ms / 1000).toFixed(1)} s: ${compiled.luts} of 16 LUTs, and proved that the RTL of the chip with these 39 words does the same as the Verilog.`]);
    rows.push(['', `${TITLES[name]} loaded: ${result.words} words in ${result.ms.toFixed(2)} ms on the host port. ${result.stay.join(', ')} went on meanwhile.`]);
    rows.push(...result.warnings.map(text => ['', `Warning: ${text}`]));
    say(rows);
    const length = result.end - result.start;
    scope.bands = [{start: result.start, end: result.end}];
    loaded = {start: result.start - 0.15 * length, span: 1.5 * length, end: result.end, show: false, compared: false};
    verdict('', 'Comparing the others with a chip without this load…');
    return true;
  } catch (error) {
    say([['error', error.message]]);
    return false;
  } finally {
    setBusy(false);
  }
}
let loaded = null;                                   // the last load: its place on the wires, and if they have to go there

function showErrors(name, which, errors, note) {
  select(name, which);
  wrong = errors.map(error => error.line).filter(Boolean);
  paint();
  if (wrong.length) reveal(wrong[0]);
  say([...note, ...errors.map(({line, text}) => ['error', line ? `Line ${line}: ${text}` : text]), ['', 'Nothing was loaded. The chip goes on as it was.']]);
  return false;
}

function showCheck({name, clocks, edges, different, first}) {
  window.quartet.check = {name, clocks, edges, different, first};
  const ms = (clocks / 60000).toFixed(1);
  loaded.compared = true;
  if (different) verdict('bad', `The others noticed: in ${different.toLocaleString('en')} clocks their pins are not as in a chip without this load.`);
  else verdict('good', `The others did not notice: ${edges.toLocaleString('en')} moves of their pins in ${ms} ms, 0 in another clock than without this load.`);
  const how = `A second chip ran the same ${ms} ms without this load.`;
  say([[different ? 'error' : '', different
    ? `${how} The pins of the other protocols differ in ${different.toLocaleString('en')} clocks, from clock ${first} on.`
    : `${how} The other protocols moved their pins ${edges.toLocaleString('en')} times, and in both chips every move is in the same clock.`]], true);
}

/** The result of the comparison, over the wires while the load can be seen there. */
function verdict(kind, text) {
  $('verdict').className = kind;
  $('verdict').textContent = (kind === 'good' ? '✓ ' : kind === 'bad' ? '✗ ' : '') + text;
  showScope();
}

// ---------------------------------------------------------------- devices
function rich(target, ...pieces) {                   // every second piece is a value
  target.replaceChildren(...pieces.map((piece, i) => i % 2 ? element('b', '', piece) : piece));
}

function showDevices({terminal, strip, ethernet, can, i2c}) {
  if (terminal?.heard.length) {
    const box = $('heard');
    box.textContent = (box.textContent + terminal.heard.map(([byte, good]) =>
      !good ? '\ufffd' : byte === 10 || byte >= 32 && byte < 127 ? String.fromCharCode(byte) : `\u27e8${byte.toString(16).padStart(2, '0')}\u27e9`).join('')).slice(-600);
    box.scrollTop = box.scrollHeight;
  }
  if (strip) {
    if (!$('leds').children.length) $('leds').append(...strip.leds.map(() => element('span', '')));
    strip.leds.forEach((colour, i) => { $('leds').children[i].style.background = colour; });
    rich($('strip'), 'Pictures: ', strip.pictures.toLocaleString('en'), '. Pulses out of the limits of the WS2812B: ', String(strip.wrong));
  }
  if (ethernet) rich($('ethernet'), 'The chip pings it. Sent: ', String(ethernet.sent), '. Answered: ',
    String(ethernet.answered), ...(ethernet.trip ? ['. Last one: ', `${(ethernet.trip / 1000).toFixed(2)} ms`] : []));
  window.quartet.failed = (can?.failed ?? 0) + (i2c?.failed ?? 0);
  if (can) rich($('can'), 'Sends ', can.last[0] || '…', ', the chip answers ', can.last[1] || '…', `. Answered: ${can.answered.toLocaleString('en')} of ${can.sent.toLocaleString('en')}`);
  if (i2c) rich($('i2c'), 'It reads from the chip: ', i2c.value === null ? '…' : `${i2c.value.toFixed(1)} °C`, `. ${i2c.reads.toLocaleString('en')} times, ${i2c.failed} failed.`);
}

function type(text, row = 0) {
  const why = 'held: what you typed, and the answer';
  if (paused) setPaused(false);
  scope.show('terminal', row, clock, why);
  return ask('type', text);
}

// ---------------------------------------------------------------- wires
function showScope() {
  const us = scope.span / 60;
  $('span').textContent = us >= 1000 ? `${+(us / 1000).toPrecision(3)} ms` : `${+us.toPrecision(3)} µs`;
  $('live').setAttribute('aria-pressed', scope.live);
  $('held').textContent = scope.live ? '' : scope.why;
  $('verdict').hidden = scope.live || !scope.bands.some(({start, end}) => end > scope.start && start < scope.start + scope.span);
}

// ---------------------------------------------------------------- the four steps
const pause = ms => new Promise(done => setTimeout(done, ms));
const made = new Set(), aside = {};                  // texts that the steps wrote, and those of the visitor that had to go

const untouched = name => ['program', 'verilog'].every(which =>
  drafts[name][which] === sources[name][which] || made.has(drafts[name][which]));

/** The text of the repository again. If the visitor had changed it, it is kept, and the row that comes back says so. */
function original(name) {
  const {program, verilog} = sources[name], had = drafts[name], ours = untouched(name);
  drafts[name] = {program, verilog};
  if (ours) return [];
  aside[name] = had;
  return [['', `This step uses the original text of ${TITLES[name]}. Yours is kept.`, 'Bring it back', () => {
    drafts[name] = aside[name];
    select(name, file);
    say([['', `Your text of ${TITLES[name]} is back. Press Load to put it into the chip.`]]);
  }]];
}

function change(name, which, from, to) {
  const note = original(name), text = drafts[name][which] = drafts[name][which].replace(from, to);
  made.add(text);
  select(name, which);
  reveal(text.split('\n').findIndex(row => row.includes(to)) + 1);
  return note;
}

const CROSSING = 'This text crosses the chip letter by letter while another part of the same chip gets a new protocol. '
  + 'Nobody stops for it, and not one letter comes late.\n';
/** The program of step 2 adds a number to each letter. What is typed has it taken away, so the answer can be read. */
function crossing() {
  const added = +(sources.terminal.loaded ?? sources.terminal.program).match(/^\.equ ADD, (\d+)/m)?.[1] || 0;
  return {text: CROSSING.replace(/[^]/g, one => String.fromCharCode(one.charCodeAt(0) - added & 255)),
    note: added ? [['', `The program of the terminal adds ${added} to each letter, so the page types each one ${added} lower. What comes back is the text.`]] : []};
}

const steps = {
  type: () => type('HAL'),
  async program() {
    if (busy) return;
    const note = change('terminal', 'program', '.equ ADD, 0', '.equ ADD, 1');
    if (await load('terminal', note)) { await pause(300); await type('HAL'); }
  },
  async verilog() {
    if (busy) return;
    const note = change('strip', 'verilog', '| tx_bit &', '| ~tx_bit &');
    if (await load('strip', note)) { scope.trigger = $('trigger').value = 'strip'; scope.span = 40 * 60; scope.follow(); }
  },
  async replace(why = []) {
    if (busy) return;
    const next = inChip('strip') ? 'ethernet' : 'strip', {text, note} = crossing();
    const kept = original(next);
    if (!why.length) select(next, 'verilog');
    else if (part === next) select(next, file);
    if (await load(next, [...why, ...kept, ...note], text)) loaded.show = true;
  },
};

// Somebody who only looks sees step 4 again and again, until they change a text.
let touched = performance.now();
for (const kind of ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart'])
  addEventListener(kind, () => { touched = performance.now(); }, {capture: true, passive: true});
setInterval(() => {
  if (!booted || busy || paused || loaded?.compared === false || document.hidden || $('slow').value !== '0') return;
  if (performance.now() - touched < window.quartet.rest || !Object.keys(TITLES).every(untouched)) return;
  touched = performance.now();
  steps.replace([['', `Nobody has touched the page for ${window.quartet.rest / 1000} seconds, so it does step 4 by itself.`]]);
}, 1000);

// ---------------------------------------------------------------- controls
for (const button of document.querySelectorAll('[data-step]')) button.onclick = () => steps[button.dataset.step]();
$('source').oninput = () => { drafts[part][file] = $('source').value; wrong = []; paint(); };
$('source').onscroll = scrolled;
$('source').onkeydown = event => {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); $('load').click(); }
};
$('load').onclick = async () => { if (await load(part)) loaded.show = true; };
$('restore').onclick = () => {
  drafts[part] = {program: sources[part].program, verilog: sources[part].verilog};
  select(part, file);
  say([['', 'The text is the one of the repository again. Press Load to put it into the chip.']]);
};
$('typed').oninput = event => {
  const text = event.target.value;
  event.target.value = '';
  if (text) type(text);
};
$('typed').onkeydown = event => { if (event.key === 'Enter') type('\n'); };
$('degrees').oninput = event => {
  $('set').textContent = `${(+event.target.value).toFixed(1)} °C`;
  ask('temperature', +event.target.value);
};
function setPaused(on) {
  paused = on;
  $('pause').textContent = on ? 'Go on' : 'Pause';
  ask('pause', on);
}
$('pause').onclick = () => setPaused(!paused);
$('slow').onchange = event => { speed = 0; ask('slow', +event.target.value); };
$('theme').onclick = () => {
  const root = document.documentElement.dataset;
  root.theme = root.theme === 'dark' ? 'light' : 'dark';
  scope.draw();
};
$('live').onclick = () => { if (scope.live) scope.hold(scope.start, scope.span, 'held'); else scope.follow(); };
$('trigger').onchange = event => { scope.trigger = event.target.value; scope.follow(); };
$('out').onclick = () => scope.step(1);
$('in').onclick = () => scope.step(-1);
window.quartet = {ask, steps, scope, rest: 30_000, get layout() { return layout; }, get busy() { return busy || !booted; }};     // for web/test.sh
setBusy(true);
showScope();
