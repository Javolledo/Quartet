# The chip in a web page

A page that runs the chip in the browser. The visitor changes a program or the Verilog of an eFPGA, presses a button, and the wires change. The last of its four steps replaces the LED strip with Ethernet while the UART, CAN and I2C keep running. A page that nobody touches for 30 seconds does that step by itself.

```
web/build.sh --serve        # makes web/build and shows it at http://localhost:8000
web/test.sh                 # tests the page that is in web/build, in Chromium
web/test.sh --all           # and in Firefox and WebKit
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

**"The others did not notice" is measured.** The chip is copied before each load. The copy gets the same inputs and the same host accesses, except the load, and the pins of the other protocols are compared in every clock. The page shows the result over the wires. Free pins do not count: they belong to nobody, and a program of their group may move them.

## Versions

| | Version | Checked with |
| --- | --- | --- |
| Emscripten | 7.0.5, official Docker image | digest |
| Pyodide | 314.0.8 | SHA-256 |
| Yosys for the web (`@yowasp/yosys`) | 0.64.1130 | SHA-256 |
| python-sat, six | 1.8.dev26, 1.17.0 | SHA-256 |
| playwright-core, only for the test | 1.60.0 | SHA-256 |

Downloads stay in `web/build.cache`. The browsers of the test are those that playwright-core installs in its own folder.

## What the test checks

1. **The chip of the page is the chip of the tests.** The page gives every input and every pin since its power-up, for 400,000 clocks or more. The model compiled for this computer gets the same inputs, and every pin must have the same level and enable in every clock. The words of the first load must be those of the native assembler and compiler.
2. **The four steps, from beginning to end.** The answers arrive, the other protocols do not move by one clock, and mistakes in a program or in the Verilog are shown in their line.
3. **Errors on purpose are noticed.** One bit of one eFPGA word is changed in the native model, and one input bit in the copy of the chip in the page. A program of the terminal writes all the `uio` pins: the chip refuses those of the others. Then the test gives it the clock wire of the I2C sensor, and the page says that the sensor was disturbed. LED pulses with a low part or a reset that is too short are counted as wrong.
4. **The page itself.** An empty Verilog, a load while the chip is paused, two fast clicks, text of the visitor that a step replaces. No error in the console, no CAN frame that fails, no request to another server, nothing wider than a phone of 400 points.

## Limits

- It is the reference model, compared with the RTL clock by clock in `verif/`. It is not silicon, and it has no gate delays.
- On a laptop it runs at about 1/20 to 1/30 of the speed of the chip, in Chromium, WebKit and the official Firefox (162). The Firefox of `web/test.sh --all` is ten times slower, because that build has no optimizing compiler for WebAssembly. A visitor does not have that one.
- The wires are ideal: the pull-up resistors of I2C have no rise time.
- The host port starts at its words, with the time that they take at 8 MHz. Its four SPI pins are not drawn.
- The LED strip in `py/ends.py` was written for this page, and is not one of the devices of `verif/devices`. It checks the high and the low part of each bit, its period and the reset, with limits that meet both data sheets of the WS2812B (V1.0 and V5).
- The comparison with a second chip covers 2 ms after each load.
