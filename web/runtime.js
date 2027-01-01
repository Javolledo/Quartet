// SPDX-License-Identifier: Apache-2.0
// The two engines of the page: the model of the chip in WebAssembly, and Python. Both workers and the tests use this file.

const LEVELS = 2 ** 19;                          // chip.cpp has 19 wires, and the clock goes above their levels
const WAVE = {uo0: 13};

/** The functions of chip.cpp, as the Python of the page and the worker call them. */
export async function openChip(make) {
  const m = await make();
  const packed = levels => (m._chip_clock() >>> 0) * LEVELS + levels;
  let seen = 0;                                  // entries of the recording that edges() has read
  let last = 0;
  const words = (at, count) => m.HEAPU32.slice(at >> 2, (at >> 2) + count);
  const chip = {
    reset(seed, record) { m._chip_reset(seed, record); seen = last = 0; },
    pulls: mask => m._chip_pulls(mask),
    run: (until, watch) => packed(m._chip_run(until, watch)),
    drive: (device, wire, level, on) => packed(m._chip_drive(device, wire, level, on)),
    host(frame, ps, half, loading) {
      const stack = m.stackSave(), at = m.stackAlloc(2 * frame.length);
      m.HEAPU16.set(frame, at >> 1);
      m._chip_host(at, frame.length, ps, half, loading ? 1 : 0);
      m.stackRestore(stack);
    },
    answers() {
      const at = m._chip_answer_data() >> 1;
      return Array.from(m.HEAPU16.subarray(at, at + m._chip_answers()));
    },
    /** Moves of one wire since the last call: [clock, level] one after another. */
    edges(wire) {
      const view = words(m._chip_view(), 2 * m._chip_view_size()), bit = WAVE[wire], found = [];
      for (; seen < view.length; seen += 2) {
        const level = view[seen + 1] >> bit & 1;
        if (level !== last) found.push(view[seen], level);
        last = level;
      }
      return found;
    },
    /** All the moves since the last call: clock and levels one after another. */
    view() {
      const view = words(m._chip_view(), 2 * m._chip_view_size());
      m._chip_view_clear();
      seen = 0;
      return view;
    },
    mark: clocks => m._chip_mark(clocks),
    compare(pins, spoil) { return Array.from(words(m._chip_compare(pins, spoil), 4)); },
    /** What the recording has, for the comparison with the native model. */
    record() {
      const take = (what, size) => Array.from(words(m._chip_record(what), size * m._chip_record_size(what)));
      return {clock: m._chip_clock() >>> 0, senses: take(0, 2), outputs: take(1, 2), requests: take(2, 4)};
    },
    read(path) {
      const stack = m.stackSave(), at = m.stackAlloc(path.length + 1);
      m.stringToUTF8(path, at, path.length + 1);
      const value = m._chip_read(at) >>> 0;
      m.stackRestore(stack);
      return value;
    },
    fights: () => m._chip_fights() >>> 0,
    lost: () => m._chip_lost() >>> 0,
  };
  return chip;
}

/** Python with the files of the repository under /quartet, in the same folders. */
export async function openPython(loadPyodide, options, files) {
  const python = await loadPyodide(options);
  for (const [path, text] of Object.entries(files)) {
    python.FS.mkdirTree('/quartet/' + path.slice(0, path.lastIndexOf('/')));
    python.FS.writeFile('/quartet/' + path, text);
  }
  python.runPython(`
import sys
sys.path[:0] = ["/quartet/" + folder for folder in (
    "web/py", "sw", "verif", "verif/devices", "examples/uart", "examples/can", "examples/eth10", "examples/i2c")]
sys.dont_write_bytecode = True
`);
  return python;
}
