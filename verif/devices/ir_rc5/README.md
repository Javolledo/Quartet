# IR RC-5: `.venv/bin/python verif/devices/ir_rc5/run.py`
`Rc5Transmitter(pin, timebase, behaviour, polarity, carrier)`: `idle()`, `send(Rc5Frame(address, command, toggle))`,
`press(address, command, frames)`. `Rc5Receiver(pin, timebase, polarity, carrier)`: `receive(timeout_ns)` raises
`TimeoutError` or `Rc5Error`; `run()` fills `frames`, `errors`. `Rc5Checker(pin, report, polarity, carrier,
min_period_ns, held)`: `run()`, `frames`. One way, no answers. One rate: 889 us for half a bit. Commands to 127.
**Wire.** One, push-pull. `carrier=False`: output of a demodulator, `active-low` (default, idle high: pull-up, 30 kOhm
in [TSOP48] p.1) or `active-high`. `carrier=True`: LED drive at 36 kHz, default `active-high`: pull it down
(`chip.pull(name, 0)`), or the checker sees a mark that never ends. Leave 5 ms of silence before you read `report`.
**Sources.** The RC-5 specification of Philips is not public. [SAA3010] Philips, June 1989, p.6-7 (format, 1.778 ms,
repeat every 64 bits); [AN3174] ST rev 2, 3.1 and Table 1 (the limits, those of ST); [SB] sbprojects.net (a 1 is silence
then carrier; bit 6 of a command is the second start bit, inverted); [Vishay] doc 80071, "The RC5 code" (32 pulses);
[TSOP48] doc 82459 rev 2.4, p.3 (marks +-4 carrier periods); sigrok `ir_rc5/pd.py` at 71f4514.

| Rule | Broken when | Source |
| :--- | :--- | :--- |
| `RC5-HALF` | half a bit is not 640 to 1140 us (up to 1240 us counts as half) | AN3174 Table 1 |
| `RC5-FULL` | a whole bit is under 1340 us (over 2220 us is `STUCK` or `LEN`) | AN3174 Table 1 |
| `RC5-BIPHASE` | no edge in the middle of a bit | AN3174 3.1 |
| `RC5-STUCK` | a mark longer than 2220 us | AN3174 Table 1 |
| `RC5-LEN` | not 14 bits | SAA3010 p.6 |
| `RC5-RATE` | average bit of a frame not 1.689 to 1.867 ms (+-5 %) | AN3174 Table 1, message time |
| `RC5-PERIOD` | start to start under 108.089 ms (`min_period_ns`) | AN3174 Table 1 |
| `RC5-REPEAT` | with `held=True`: an equal frame later than 119.467 ms | AN3174 Table 1 |
| `RC5-CARRIER` | a carrier period not 27.233 to 28.349 us | AN3174 Table 1 |
| `RC5-DUTY` | duty under 20 % or over 50 % | 25 or 33 % AN3174 3.1, 50 % SAA3010 p.6; 20 is own |
| `RC5-BURST` | not 32 pulses, +-1, for each half bit | Vishay; the +-1 is own |

A frame of wrong shape gives one rule and is not in `frames`; `RATE`, `PERIOD` and `REPEAT` keep it. The first edge is
taken as the middle of S1. The receiver refuses every interval outside `HALF` and `FULL`, by its own clock.
**Checked with sigrok** (`sigrok-cli` is not here): the unchanged `pd.py`, with a stand-in for its module, read 2400
frames of the transmitter from VCD files as sent, both polarities and protocols. It is more lenient than the checker.
**Missing.** No parity in RC-5: one whole bit turned over is another good frame. Not modelled: light, gain and delay of
the IR receiver, rise and fall, meaning of addresses and commands. Not checked: that the toggle bit follows the key
(compare `frames`). No other carriers, no RC-5x of 20 bits, no RC-6.

[SAA3010]: https://static.chipdip.ru/lib/238/DOC000238159.pdf
[AN3174]: https://www.st.com/resource/en/application_note/an3174-implementing-receivers-for-infrared-remote-control-protocols-using-stm32f10xxx-microcontrollers-stmicroelectronics.pdf
[SB]: https://www.sbprojects.net/knowledge/ir/rc5.php
[Vishay]: https://www.vishay.com/docs/80071/dataform.pdf
[TSOP48]: https://www.vishay.com/docs/82459/tsop48.pdf
