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
let layout = [], clock = 0, booted = false, busy = false, speed = 0, drawn = 0;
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
  const made = rows.map(([kind, text]) => element('p', kind, text));
  if (more) $('result').append(...made); else $('result').replaceChildren(...made);
  $('result').scrollTop = $('result').scrollHeight;
}

function setBusy(on) {
  busy = on;
  for (const button of document.querySelectorAll('#steps button, .actions button')) button.disabled = on;
}

/** Loads the drafts of a protocol. Compiles the Verilog first if nobody has done it. Returns true if the chip has it. */
async function load(name) {
  if (busy || !booted) return false;
  setBusy(true);
  try {
    const {program, verilog} = drafts[name];
    let result = await ask('load', {name, program, verilog}), compiled = null;
    if (result.compile) {
      compiled = await compile(verilog);
      if (compiled.errors) return showErrors(name, 'verilog', compiled.errors);
      await ask('words', {verilog, image: compiled});
      result = await ask('load', {name, program, verilog});
    }
    if (result.errors) return showErrors(name, 'program', result.errors);
    sources[name].loaded = program;
    lines[name] = result.lines;
    layout = result.layout;
    wrong = [];
    showLayout();
    if (name === part) paint();
    const rows = [];
    if (compiled) rows.push(['', `Verilog compiled in ${(compiled.ms / 1000).toFixed(1)} s: ${compiled.luts} of 16 LUTs, and proved that the RTL of the chip with these 39 words does the same as the Verilog.`]);
    rows.push(['', `${TITLES[name]} loaded: ${result.words} words in ${result.ms.toFixed(2)} ms on the host port. ${result.stay.join(', ')} went on meanwhile.`]);
    rows.push(...result.warnings.map(text => ['', `Warning: ${text}`]));
    say(rows);
    const length = result.end - result.start;
    scope.bands = [{start: result.start, end: result.end}];
    loaded = {start: result.start - 0.15 * length, span: 1.5 * length, end: result.end};
    return true;
  } catch (error) {
    say([['error', error.message]]);
    return false;
  } finally {
    setBusy(false);
  }
}
let loaded = null;

function showErrors(name, which, errors) {
  select(name, which);
  wrong = errors.map(error => error.line).filter(Boolean);
  paint();
  if (wrong.length) reveal(wrong[0]);
  say([...errors.map(({line, text}) => ['error', line ? `Line ${line}: ${text}` : text]), ['', 'Nothing was loaded. The chip goes on as it was.']]);
  return false;
}

function showCheck({name, clocks, edges, different, first}) {
  window.quartet.check = {name, clocks, edges, different, first};
  const how = `A second chip ran the same ${(clocks / 60000).toFixed(1)} ms without this load.`;
  say([[different ? 'error' : '', different
    ? `${how} The pins of the other protocols differ in ${different.toLocaleString('en')} clocks, from clock ${first} on.`
    : `${how} The other protocols moved their pins ${edges.toLocaleString('en')} times, and in both chips every move is in the same clock.`]], true);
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
    rich($('strip'), 'Pictures: ', strip.pictures.toLocaleString('en'), '. Pulses out of the limits: ', String(strip.wrong));
  }
  if (ethernet) rich($('ethernet'), 'The chip pings it. Sent: ', String(ethernet.sent), '. Answered: ',
    String(ethernet.answered), ...(ethernet.trip ? ['. Last one: ', `${(ethernet.trip / 1000).toFixed(2)} ms`] : []));
  if (can) rich($('can'), 'Sends ', can.last[0] || '…', ', the chip answers ', can.last[1] || '…', `. Answered: ${can.answered.toLocaleString('en')} of ${can.sent.toLocaleString('en')}`);
  if (i2c) rich($('i2c'), 'It reads from the chip: ', i2c.value === null ? '…' : `${i2c.value.toFixed(1)} °C`, `. ${i2c.reads.toLocaleString('en')} times, ${i2c.failed} failed.`);
}

function type(text, row = 0) {
  const why = 'held: what you typed, and the answer';
  scope.show('terminal', row, clock, why);
  return ask('type', text);
}

// ---------------------------------------------------------------- wires
function showScope() {
  const us = scope.span / 60;
  $('span').textContent = us >= 1000 ? `${+(us / 1000).toPrecision(3)} ms` : `${+us.toPrecision(3)} µs`;
  $('live').setAttribute('aria-pressed', scope.live);
  $('held').textContent = scope.live ? '' : scope.why;
}

/** Waits until the load is over, and shows it on the wires. */
function showLoad() {
  if (!loaded) return;
  const {start, span, end} = loaded;
  const timer = setInterval(() => {
    if (clock < end + 0.35 * span) return;
    clearInterval(timer);
    scope.hold(start, span, 'held: the load is the shaded time');
  }, 50);
}

const pause = ms => new Promise(done => setTimeout(done, ms));
function change(name, which, from, to) {
  drafts[name][which] = drafts[name][which].includes(from) ? drafts[name][which].replace(from, to) : sources[name][which].replace(from, to);
  select(name, which);
  const line = drafts[name][which].split('\n').findIndex(row => row.includes(to)) + 1;
  reveal(line);
}
const steps = {
  type: () => type('HAL'),
  async program() {
    change('terminal', 'program', '.equ ADD, 0', '.equ ADD, 1');
    if (await load('terminal')) { await pause(300); await type('HAL'); }
  },
  async verilog() {
    change('strip', 'verilog', '(tx_bit | ~ph[0])', '(~tx_bit | ~ph[0])');
    if (await load('strip')) { scope.trigger = $('trigger').value = 'strip'; scope.span = 40 * 60; scope.follow(); }
  },
  async replace() {
    const next = inChip('strip') ? 'ethernet' : 'strip';
    drafts[next] = {program: sources[next].program, verilog: sources[next].verilog};
    select(next, 'verilog');
    await ask('type', 'This text crosses the chip while another part of it gets a new protocol. ');
    if (await load(next)) showLoad();
  },
};

// ---------------------------------------------------------------- controls
for (const button of document.querySelectorAll('[data-step]')) button.onclick = () => steps[button.dataset.step]();
$('source').oninput = () => { drafts[part][file] = $('source').value; wrong = []; paint(); };
$('source').onscroll = scrolled;
$('source').onkeydown = event => {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); $('load').click(); }
};
$('load').onclick = async () => { if (await load(part)) showLoad(); };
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
$('pause').onclick = event => {
  const on = event.target.textContent === 'Pause';
  event.target.textContent = on ? 'Go on' : 'Pause';
  ask('pause', on);
};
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
window.quartet = {ask, steps, scope, get layout() { return layout; }, get busy() { return busy || !booted; }};     // for web/test.sh
setBusy(true);
showScope();
