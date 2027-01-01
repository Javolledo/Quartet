// SPDX-License-Identifier: Apache-2.0
// From Verilog to the 39 words of an eFPGA, with the compiler of the repository: Yosys, a MaxSAT solver, a SAT solver, and
// a proof against the RTL of the chip. It is a worker of its own, so the chip goes on meanwhile, and it only starts when
// somebody changes a Verilog, because Yosys is the largest file of the page.
import {loadPyodide} from './pyodide/pyodide.mjs';
import {openPython} from './runtime.js';

const say = text => postMessage({is: 'progress', text});

async function start() {
  const fetched = percent => say(`Fetching the Verilog compiler (Yosys and a SAT solver), only the first time: ${percent} %`);
  fetched(0);
  const python = (async () => {
    const files = await (await fetch('files.json')).json();
    const made = await openPython(loadPyodide, {indexURL: new URL('./pyodide/', import.meta.url).href}, files);
    await made.loadPackage('python-sat', {messageCallback() {}});
    return made;
  })();
  const {runYosys} = await import('./yosys/bundle.js');
  await runYosys(['-V'], {}, {stdout: null, stderr: null,
    fetchProgress: ({doneLength, totalLength}) => fetched(Math.floor(100 * doneLength / totalLength))});
  const synth = (await python).pyimport('synth');
  synth.install((command, files) => {
    const decoder = new TextDecoder();
    let log = '', code = 0, tree;
    const add = bytes => { if (bytes) log += decoder.decode(bytes); };
    try {
      tree = runYosys(command.toJs(), JSON.parse(files), {synchronously: true, stdout: add, stderr: add, decodeASCII: true});
    } catch (error) {
      if (!('code' in error)) throw error;
      ({code, files: tree} = error);
    }
    const found = Object.entries(tree ?? {}).filter(([, data]) => typeof data === 'string' || data instanceof Uint8Array)
      .map(([name, data]) => [name, typeof data === 'string' ? data : decoder.decode(data)]);
    return {code, log, files: Object.fromEntries(found)};
  });
  return synth;
}

const ready = start();
ready.catch(() => {});
onmessage = async ({data: {id, verilog}}) => {
  try {
    const synth = await ready;
    say('Compiling, and proving the result against the RTL of the chip.');
    const begin = performance.now();
    const result = JSON.parse(synth.compile_text(verilog, true));
    postMessage({is: 'answer', id, result: {...result, ms: performance.now() - begin}});
  } catch (error) {
    postMessage({is: 'answer', id, error: String(error.message ?? error)});
  }
};
