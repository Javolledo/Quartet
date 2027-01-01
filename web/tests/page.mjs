// SPDX-License-Identifier: Apache-2.0
// The page in a browser without a window. Two visitors at the same time: one only records, the other does the whole story.
//     node page.mjs <folder of the page> <folder of playwright-core> <record.json> [folder for pictures]
import {createServer} from 'node:http';
import {readFile, writeFile} from 'node:fs/promises';
import {join, normalize} from 'node:path';
import {pathToFileURL} from 'node:url';

const [root, playwright, record, pictures] = process.argv.slice(2);
const {chromium} = (await import(pathToFileURL(join(playwright, 'index.js')))).default;
const TYPES = {html: 'text/html', js: 'text/javascript', mjs: 'text/javascript', css: 'text/css', wasm: 'application/wasm', json: 'application/json'};
const RECORDED = 400_000;                                    // clocks: the first load takes 140,000
const WAIT = {timeout: 40_000};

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
const browser = await chromium.launch();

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
  await page.waitForFunction(() => quartet.firstWire && !quartet.busy, null, WAIT);
  return page;
}
const heard = (page, text) => page.waitForFunction(text => document.getElementById('heard').textContent.endsWith(text), text, WAIT);
const verdict = (page, name) => page.waitForFunction(name => quartet.check?.name === name && quartet.check, name, WAIT).then(found => found.jsonValue());
const idle = page => page.waitForFunction(() => !quartet.busy, null, WAIT);
const picture = (page, name, options) => pictures && page.screenshot({path: join(pictures, name), ...options});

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
  check(!page.problems.length, `a visitor who only looks: no errors ${page.problems}`);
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
  await page.fill('#source', (await page.inputValue('#source')).replace('wait_mid <= restart', 'wait_mid <= restarted'));
  await page.click('#load');
  await page.waitForSelector('#result .error');
  check(/Line 15/.test(await page.textContent('#result')), 'an error in the Verilog is shown in its line');

  await idle(page);
  await page.click('[data-step=replace]');
  await page.waitForFunction(() => +document.querySelector('#ethernet b:nth-of-type(2)')?.textContent >= 3, null, WAIT);
  const third = await verdict(page, 'ethernet');
  check(!third.different && third.edges > 100, `Ethernet in the place of the LED strip answers pings. The others: ${third.edges} moves in ${third.clocks} clocks, all in the same one`);
  await page.waitForFunction(() => !quartet.scope.live, null, WAIT);
  await page.waitForTimeout(300);
  await picture(page, 'dark.png');

  await page.evaluate(() => quartet.ask('spoil', 1 << 8));             // ui3, where the UART listens
  await page.click('[data-step=replace]');
  const wrong = await verdict(page, 'strip');
  check(wrong.different, `one input bit changed on purpose in the second chip: ${wrong.different} clocks differ, and the page says it`);
  check(await page.locator('#result .error').count() === 1, 'in red');
  check(!page.problems.length, `no errors, and nothing is asked from another server ${page.problems}`);
  await page.close();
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
  await laptop.close();
}

let code = 0;
try {
  await Promise.all([recording(), story(), looks()]);
} catch (error) {
  console.error(error.message);
  code = 1;
}
await browser.close();
server.close();
process.exit(code);
