# The chip in a web page

A page that runs the chip in the browser. The visitor changes a program or the Verilog of an eFPGA, presses a button, and the wires change. The last of its four steps replaces the LED strip with Ethernet while the UART, CAN and I2C keep running.

```
web/build.sh --serve        # makes web/build and shows it at http://localhost:8000
web/test.sh                 # tests the page that is in web/build
```

`build.sh` needs Docker, `curl`, and the Python of the repository (`.venv`, or another one in `PYTHON`) with Yosys, as the other tools do. `test.sh` also needs Node. `web/build` is a folder of static files: any web server shows it, GitHub Pages too. It is not in Git.

## What runs where

Nothing leaves the browser: there is no server, and every file comes from the same place as the page.

| Part | Source | Runs as |
| --- | --- | --- |
| The chip | `verif/model/model.cpp`, with the eFPGAs as their configuration words say (`verif/lockstep/fabric.h`) | WebAssembly, in `worker.js` |
| Wires, input synchronizers, host port and recording | `chip.cpp` | WebAssembly, with the chip |
| Assembler, board and link | `sw/quartet`, not changed | Python (Pyodide), in `worker.js` |
| Devices at the other end of the wires | `verif/devices`, not changed, plus `py/ends.py` | Python, in `worker.js` |
| Verilog compiler, with its proof | `sw/quartet/fabric.py` with Yosys and a SAT solver | `compile.js`, a second worker: the chip goes on while it compiles |
| Editor, map and wires | `index.html`, `app.js`, `scope.js` | the page |

The eFPGA words of the examples are compiled and proved by `build.py`, with the native compiler. Yosys is only loaded when a visitor changes some Verilog.

`py/cocotb` is a small replacement for cocotb: the clock, timers and edges that the devices ask for, over the wires of the model.

**"The others did not notice" is measured.** The chip is copied before each load. The copy gets the same inputs and the same host accesses, except the load, and the pins of the other protocols are compared in every clock. The page shows the result.

## Versions

| | Version | Checked with |
| --- | --- | --- |
| Emscripten | 7.0.5, official Docker image | digest |
| Pyodide | 314.0.8 | SHA-256 |
| Yosys for the web (`@yowasp/yosys`) | 0.64.1130 | SHA-256 |
| python-sat, six | 1.8.dev26, 1.17.0 | SHA-256 |
| playwright-core, only for the test | 1.60.0 | SHA-256 |

Downloads stay in `web/build.cache`. The browser of the test is the one that playwright-core installs in its own folder.

## What the test checks

1. **The chip of the page is the chip of the tests.** The page gives every input and every pin since its power-up, for 400,000 clocks or more. The model compiled for this computer gets the same inputs, and every pin must have the same level and enable in every clock. The words of the first load must be those of the native assembler and compiler.
2. **The four steps, from beginning to end.** The answers arrive, the other protocols do not move by one clock, and mistakes in a program or in the Verilog are shown in their line.
3. **Errors on purpose are noticed.** One bit of one eFPGA word is changed in the native model, and one input bit in the copy of the chip in the page.
4. **The page itself.** No error in the console, no request to another server, nothing wider than a phone of 400 points.

## Limits

- It is the reference model, compared with the RTL clock by clock in `verif/`. It is not silicon, and it has no gate delays.
- It runs at about 1/20 of the speed of the chip on a laptop.
- The wires are ideal: the pull-up resistors of I2C have no rise time.
- The host port starts at its words, with the time that they take at 8 MHz. Its four SPI pins are not drawn.
- The LED strip in `py/ends.py` was written for this page. It checks the pulse widths, but it is not one of the reviewed devices of `verif/devices`.
- The comparison with a second chip covers 2 ms after each load.
