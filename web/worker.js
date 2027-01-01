// SPDX-License-Identifier: Apache-2.0
// The chip, its devices and its host computer. All of it runs here, so the page never waits.
import {loadPyodide} from './pyodide/pyodide.mjs';
import makeChip from './chip.mjs';
import {openChip, openPython} from './runtime.js';

const SEED = 1;                         // of the memories at power-up
const RECORD = 600_000;                 // clocks from power-up that the test can ask for
const BUDGET = 12, REST = 4;            // ms of work, and then the page may say something
const THREADS = ['c0.t0', 'c0.t1', 'c0.t2', 'c0.t3', 'c1.t0', 'c1.t1', 'c1.t2', 'c1.t3'];

let chip, page;
let paused = false, slow = 0;           // slow: how many times slower than the chip, 0 as fast as it goes
let before = 0;

const text = async name => {
  const answer = await fetch(name);
  if (!answer.ok) throw new Error(`${name}: ${answer.status}`);
  return answer.text();
};

async function start() {
  const [files, words, made] = await Promise.all([text('files.json'), text('words.json'), openChip(makeChip)]);
  chip = made;
  const python = await openPython(loadPyodide, {indexURL: new URL('./pyodide/', import.meta.url).href}, JSON.parse(files));
  python.globals.set('chip', chip);
  python.globals.set('words', words);
  page = python.runPython('from page import Page\nPage(chip, words)');
  boot();
  loop();
}

function boot() {
  chip.reset(SEED, RECORD);
  page.boot();
  const load = page.first_load.toJs({dict_converter: Object.fromEntries});
  postMessage({is: 'boot', load, layout: JSON.parse(page.layout())});
  send({clock: chip.read('time'), notes: [], state: {}}, 0);
}

function send(news, speed) {
  const view = chip.view();
  const at = THREADS.map(name => chip.read(name + '.pc'));
  const run = [chip.read('c0.run'), chip.read('c1.run')];
  postMessage({is: 'news', ...news, view, at, run, speed, faults: {fights: chip.fights(), lost: chip.lost()}}, [view.buffer]);
}

function loop() {
  const now = performance.now(), passed = Math.min(now - before, 100);
  before = now;
  if (!paused) {
    const most = slow ? 1000 * passed / slow : 1e6;
    const from = chip.read('time');
    const news = JSON.parse(page.pump(BUDGET, most));
    const spent = slow ? passed : performance.now() - now;
    send(news, (news.clock - from) / 60000 / spent);
  }
  setTimeout(loop, REST);
}

const actions = {
  boot,
  type: text => page.type_text(text),
  temperature: degrees => page.temperature(degrees),
  source: name => JSON.parse(page.source(name)),
  lines: name => JSON.parse(page.lines(name)),
  load({name, program, verilog, text}) {
    const result = JSON.parse(page.load(name, program, verilog, text));
    if ('words' in result) {
      result.layout = JSON.parse(page.layout());
      result.lines = JSON.parse(page.lines(name));
    }
    return result;
  },
  words: ({verilog, image}) => page.add_words(verilog, JSON.stringify(image)),
  restore(name) { page.restore_source(name); return JSON.parse(page.source(name)); },
  pause(on) { paused = on; },
  slow(times) { slow = times; },
  record: () => chip.record(),
  spoil: bits => page.spoil(bits),
  steal: () => page.steal(),
};

onmessage = ({data: {id, action, value}}) => {
  try {
    const result = actions[action](value);
    postMessage({is: 'answer', id, result: result?.toJs ? undefined : result});
  } catch (error) {
    postMessage({is: 'answer', id, error: String(error.message ?? error)});
  }
};
start().catch(error => postMessage({is: 'broken', text: String(error.message ?? error)}));
