// SPDX-License-Identifier: Apache-2.0
// The page in a browser without a window. Three visitors at the same time: one only records, one does the whole story, and
// one does what nobody should do. Then how it looks.
//     node page.mjs <folder of the page> <folder of playwright-core> <browser> <record.json> [folder for pictures]
import {createServer} from 'node:http';
import {readFile, writeFile} from 'node:fs/promises';
import {join, normalize} from 'node:path';
import {pathToFileURL} from 'node:url';

const [root, playwright, engine, record, pictures] = process.argv.slice(2);
const browsers = (await import(pathToFileURL(join(playwright, 'index.js')))).default;
const TYPES = {html: 'text/html', js: 'text/javascript', mjs: 'text/javascript', css: 'text/css', wasm: 'application/wasm', json: 'application/json'};
const RECORDED = 400_000;                                    // clocks: the first load takes 140,000
const WAIT = {timeout: engine === 'chromium' ? 40_000 : 120_000};

const server = createServer(async (request, response) => {
  const path = normalize(new URL(request.url, 'http://page').pathname).replace(/\/$/, '/index.html');
  try {
    const data = await readFile(join(root, path));
    response.writeHead(200, {'content-type': TYPES[path.split('.').pop()] ?? 'application/octet-stream'}).end(data);
  } catch {
    response.writeHead(404).end();
  }
}).listen(0, '127.0.0.1');
await new Promise(done => server.once('listening', done));
const address = `http://127.0.0.1:${server.address().port}/`;
const browser = await browsers[engine].launch();

function check(good, text) {
  if (!good) throw new Error(`failed: ${text}`);
  console.log(`- ${text}`);
}

async function open(theme, width, height, scale = 1) {
  const page = await browser.newPage({viewport: {width, height}, deviceScaleFactor: scale});
  page.problems = [];
  page.on('pageerror', error => page.problems.push(error.message));
  page.on('console', message => { if (message.type() === 'error') page.problems.push(message.text()); });
  page.on('request', request => { if (!/^(data|blob):/.test(request.url()) && !request.url().startsWith(address)) page.problems.push(`asks ${request.url()}`); });
  await page.goto(`${address}?theme=${theme}`);
  await page.waitForFunction(() => window.quartet?.firstWire && !quartet.busy, null, WAIT);
  await page.evaluate(() => { quartet.rest = Infinity; });               // only one test waits for the page to start alone
  return page;
}
const heard = (page, text) => page.waitForFunction(text => document.getElementById('heard').textContent.endsWith(text), text, WAIT);
const verdict = (page, name) => page.waitForFunction(name => quartet.check?.name === name && quartet.check, name, WAIT).then(found => found.jsonValue());
const idle = page => page.waitForFunction(() => !quartet.busy, null, WAIT);
const picture = (page, name, options) => pictures && page.screenshot({path: join(pictures, name), ...options});

/** At the end of every visit. */
async function fine(page, who) {
  const faults = await page.evaluate(() => quartet.faults), failed = await page.evaluate(() => quartet.failed);
  check(!page.problems.length && !faults.fights && !faults.lost && !failed,
    `${who}: no errors, no CAN frame or I2C transfer that fails, nothing asked from another server, no wire driven by two, no word of the host lost ${page.problems}`);
}
const choose = (page, part, file) => page.click(`#parts button:nth-child(${part})`).then(() => page.click(`#files button:nth-child(${file})`));
const edit = async (page, from, to) => page.fill('#source', (await page.inputValue('#source')).replace(from, to));
const wrong = page => page.$eval('#strip b:nth-of-type(2)', found => +found.textContent);
const pictured = page => page.$eval('#strip b', found => +found.textContent);

async function recording() {
  const page = await open('light', 1280, 800);
  await page.evaluate(() => quartet.ask('type', 'The same in both models.'));
  const late = Date.now() + WAIT.timeout;
  while (await page.evaluate(() => quartet.ask('record').then(found => found.clock)) < RECORDED) {
    if (Date.now() > late) throw new Error('failed: the chip does not run');
    await page.waitForTimeout(100);
  }
  await page.evaluate(() => quartet.ask('pause', true));
  const found = await page.evaluate(() => quartet.ask('record'));
  await writeFile(record, JSON.stringify({...found, clock: Math.min(found.clock, 600_000)}));
  await fine(page, 'a visitor who only looks');
  await page.close();
}

async function story() {
  const page = await open('dark', 1280, 800);
  console.log(`- the first wire moves after ${(await page.evaluate(() => quartet.firstWire)).toFixed(1)} s, without the time of the network`);
  await page.fill('#typed', 'HAL');
  await heard(page, 'HAL');
  check(true, 'the chip answers HAL');
  await page.click('[data-step=program]');
  await heard(page, 'IBM');
  const first = await verdict(page, 'terminal');
  check(!first.different && first.edges, `one line of the program changed: IBM. The others: ${first.edges} moves, all in the same clock`);

  await page.fill('#source', (await page.inputValue('#source')).replace('jmp   loop', 'jmp   nowhere'));
  await page.click('#load');
  await page.waitForSelector('#result .error');
  check(/Line 15.*nowhere/.test(await page.textContent('#result')) && await page.locator('#gutter .wrong').count() === 1, 'an error in the program is shown in its line');
  await page.fill('#typed', 'HAL');
  await page.waitForFunction(() => document.getElementById('heard').textContent.endsWith('IBMIBM'), null, WAIT);
  check(true, 'and the chip goes on with the old program');

  const colours = () => page.$$eval('#leds span', all => all.map(one => one.style.background).sort().join());
  const before = await colours();
  const opposite = before.replace(/\d+/g, value => 255 - value).split(/,(?=rgb)/).sort().join();
  await page.click('[data-step=verilog]');
  await page.waitForFunction(want => [...document.querySelectorAll('#leds span')].map(one => one.style.background).sort().join() === want, opposite, WAIT);
  const second = await verdict(page, 'strip');
  check(!second.different && second.edges, `Verilog compiled, proved and loaded: opposite colours. The others: ${second.edges} moves, all in the same clock`);
  await idle(page);
  await page.click('#files button:nth-child(2)');
  await page.fill('#source', (await page.inputValue('#source')).replace('tx_stall = ~last', 'tx_stall = ~lost'));
  await page.click('#load');
  await page.waitForSelector('#result .error');
  check(/Line 15.*lost/.test(await page.textContent('#result')), 'an error in the Verilog is shown in its line');

  await idle(page);
  check(await wrong(page) === 0 && await pictured(page) > 1, 'every pulse of the LED strip is inside the limits');

  await page.evaluate(() => { const button = document.querySelector('[data-step=replace]'); button.click(); button.click(); });
  await page.waitForFunction(() => +document.querySelector('#ethernet b:nth-of-type(2)')?.textContent >= 3, null, WAIT);
  const third = await verdict(page, 'ethernet');
  check(!third.different && third.edges > 100, `Ethernet in the place of the LED strip answers pings. The others: ${third.edges} moves in ${third.clocks} clocks, all in the same one`);
  await page.waitForFunction(() => !quartet.scope.live, null, WAIT);
  check(/not one letter comes late/.test(await page.textContent('#heard')), 'after step 2, step 4 still writes a sentence that one can read');
  check(await page.evaluate(() => quartet.layout.some(one => one.name === 'ethernet')), 'two fast clicks on step 4 do it once');
  check(/^✓.* 0 in another clock/.test(await page.textContent('#verdict')) && await page.isVisible('#verdict'), 'the result is over the wires, with its numbers');
  check(/Yours is kept/.test(await page.textContent('#result')) === false, 'Ethernet had no text of the visitor');

  await page.evaluate(() => quartet.ask('spoil', 1 << 8));             // ui3, where the UART listens
  await page.click('[data-step=replace]');
  const different = await verdict(page, 'strip');
  check(different.different, `one input bit changed on purpose in the second chip: ${different.different} clocks differ, and the page says it`);
  check(await page.locator('#result .error').count() === 1 && /^✗/.test(await page.textContent('#verdict')), 'in red, and over the wires');
  check(/Yours is kept/.test(await page.textContent('#result')), 'the text that the visitor had for the strip is not lost');
  await page.click('#result button');
  check(/~lost/.test(await page.inputValue('#source')), 'and one click brings it back');
  console.log(`- the chip runs at ${await page.textContent('#speed')}`);
  await fine(page, 'the whole story');
  await page.close();
}

async function mistakes() {
  const page = await open('light', 1024, 700);
  for (const width of [1024, 1181, 1280]) {
    await page.setViewportSize({width, height: 700});
    check(!await page.$$eval('#map .cell', all => all.filter(one => one.scrollWidth > one.clientWidth).length), `nothing of the map is cut at ${width} points`);
  }
  await choose(page, 2, 2);
  await page.fill('#source', '');
  await page.click('#load');
  await page.waitForSelector('#result .error');
  await idle(page);
  const before = await page.textContent('#clock');
  await page.waitForFunction(before => document.getElementById('clock').textContent !== before, before, WAIT);
  check(/Nothing was loaded/.test(await page.textContent('#result')), `an empty Verilog is an error like another: ${await page.textContent('#result .error')}`);
  await page.click('#restore');

  await edit(page, 'tx_bit & step < 6', 'tx_bit & step < 7');       // the low part of a 1 is now 467 ns
  await page.click('#load');
  await page.waitForFunction(() => +document.querySelector('#strip b:nth-of-type(2)').textContent > 0, null, WAIT);
  check(true, 'a strip whose low parts are too short is noticed');
  await idle(page);
  await page.click('#restore');
  await choose(page, 2, 1);
  await edit(page, 'PAUSE, 21000', 'PAUSE, 12000');                 // 190 us of silence: enough for V1.0 only
  await page.evaluate(() => { quartet.check = null; });
  await page.click('#load');
  await verdict(page, 'strip');
  const shown = [await pictured(page), await wrong(page)];
  await page.waitForFunction(was => +document.querySelector('#strip b:nth-of-type(2)').textContent > was, shown[1], WAIT);
  check(await pictured(page) === shown[0], 'and a silence that is too short for a reset');
  await page.click('#restore');

  await choose(page, 1, 1);
  const attack = 'loop: li r0, 0xFF00\n st r0, SYS.PORT\n li r0, 0xFFFF\n st r0, SYS.PORT\n jmp loop';
  const again = async () => {
    await page.evaluate(() => { quartet.check = null; });
    await page.fill('#source', attack);
    await page.click('#load');
    return verdict(page, 'terminal');
  };
  await page.click('#pause');
  const allowed = await again();
  check(!allowed.different && allowed.edges, `a program that writes all the uio pins: the chip refuses those of the others, ${allowed.edges} moves in the same clock`);
  check(await page.textContent('#pause') === 'Pause', 'the chip was paused, and the load lets it go on');
  await page.click('#restore');
  await page.click('#load');
  await idle(page);
  await page.evaluate(() => quartet.ask('steal'));
  const disturbed = await again();
  check(disturbed.different, `with the clock of the I2C sensor given to the group of that program, it does disturb it: ${disturbed.different} clocks differ`);
  await page.evaluate(() => quartet.ask('boot'));
  check(!page.problems.length, `what nobody should do: no errors ${page.problems}`);
  await page.close();

  const alone = await open('light', 1280, 800);
  await alone.evaluate(() => { quartet.rest = 1000; });
  const found = await verdict(alone, 'ethernet');
  await alone.evaluate(() => { quartet.rest = Infinity; });
  check(!found.different && /by itself/.test(await alone.textContent('#result')), 'a page that nobody touches does step 4 by itself');
  await fine(alone, 'a page that nobody touches');
  await alone.close();
}

async function looks() {
  const phone = await open('light', 400, 800, 2);
  await phone.click('[data-step=type]');
  await heard(phone, 'HAL');
  await phone.waitForFunction(() => !quartet.scope.live, null, WAIT);
  check(await phone.evaluate(() => document.documentElement.scrollWidth) <= 400, 'nothing is wider than a phone of 400 points');
  await picture(phone, 'phone.png', {fullPage: true});
  await phone.close();
  const laptop = await open('light', 1280, 800);
  await laptop.click('[data-step=type]');
  await laptop.waitForFunction(() => !quartet.scope.live, null, WAIT);
  check(await laptop.evaluate(() => document.documentElement.scrollHeight) <= 800, 'all of it fits into a laptop screen of 1280 x 800');
  await picture(laptop, 'light.png');
  if (pictures) await best(laptop);
  await laptop.close();
}

/** The picture of step 4: all the others have something on their wires during the load. */
async function best(page) {
  for (const theme of ['light', 'dark']) {
    await page.evaluate(theme => { document.documentElement.dataset.theme = theme; }, theme);
    for (let round = 0; round < 12; round++) {
      await page.evaluate(() => { quartet.check = null; quartet.scope.follow(); });
      const next = await page.evaluate(() => quartet.layout.some(one => one.name === 'strip') ? 'ethernet' : 'strip');
      await page.click('[data-step=replace]');
      await verdict(page, next);
      await page.waitForFunction(() => !quartet.scope.live, null, WAIT);
      if (next === 'ethernet' && await page.evaluate(() => {
        const {bands: [{start, end}], notes} = quartet.scope;
        return notes.strip.some(note => note.start > quartet.scope.start && note.end < start + 0.1 * (end - start))
          && notes.can.filter(note => note.start > start && note.end < end).length > 0;
      })) break;
    }
    await page.waitForTimeout(300);
    await picture(page, theme === 'light' ? 'step4.png' : 'dark.png');
  }
}

let code = 0;
try {
  await Promise.all([recording(), story(), mistakes()]);
  await looks();
} catch (error) {
  console.error(error.message);
  code = 1;
}
await browser.close();
server.close();
process.exit(code);
