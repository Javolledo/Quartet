# Log

One try, 1 January 2027, times in CET. Start 15:46:41.

- 15:48 Repository cloned, the bench runs. The model does about 9 million clocks a second, so a minute of DCF77 at 60 MHz
  takes 7 minutes of the computer.
- 15:53 **First correct bit on a pin**, and with it a whole minute: the first run of `send.s` (chip at 60 kHz, real times
  on the wire).
- 16:00 The same minute on the RTL, 7 minutes of the computer.
- About 16:12 First minute received. Until then every sample was inverted: `tstp` sets z if the level is *not* there. The manual
  says so, and I had read it the other way.
- 16:27 The filter let a pulse of 8 ms pass with ticks of 5 ms. One more sample, and nothing below 10 ms passes.
- 16:32 A disturbance that touches a pulse made a good 1 of a 0, in a bit without parity. No receiver can notice that. The
  window for the next pulse is now 150 ms instead of 200, the test asks for the time to be right, and README.md says it.
- 16:35 The RTL showed that the host read words that nobody had written, in a minute of 5 pulses. They
  are now 0 from the load.
- 16:41 A whole minute at 60 MHz and real seconds, sent and received by one chip on one wire (`whole_minute`, 433 s).
- 16:53 **Everything green**: 29 tests of 29 on the model in one run (`CLUSTERS=2`), and on the RTL the three short ones and a
  whole minute in each direction (`DCF77_FULL=1`).

## Questions that the documents did not answer

- **How wide may a pulse be at the output of a module?** PTB gives only 0.1 s and 0.2 s. Data sheets: Meinberg RU226 60 to
  130 and 160 to 230 ms, Atmel T4227 70 to 130 and 170 to 235 ms. The numbers are from a web search, not from the sheets.
- **How far may a second be off?** PTB gives no number for a module. 150 ms is an own choice.
- **How does the first minute of a sender become readable?** PTB never stops sending. The lead mark is an own choice, from the
  decoder of sigrok, which wants 1.6 to 2.4 s between two pulses before bit 0.
- **How is a protocol with seconds tested in a simulator of 60 MHz?** Nothing in the documents. `Chip(hz=60_000)` with real
  times on the wire does it. Then a transfer of the host may have four words at most, because the bench gives up after 10 ms
  (verif/bench/bench.py:215), which its README does not say.
- **Why is `quartet.timing` without a limit for a loop that is never late?** A subroutine that returned through `r6` to
  two places was too much for it. With one return register it proves both programs: 20 clocks left of 300 to receive, 140
  to send.

## What the chip could not do, or what was not tried

- The carrier of 77.5 kHz and its phase modulation were not tried. Only the wire behind a receiver module is here.
- On the RTL the clock was 60 kHz in all the tests. 60 MHz ran on the model only.
- No real module and no real chip. `sigrok-cli` needs Docker, which was not allowed: the source of its decoder ran in Python
  with a small stand-in for its library, on the edges of four minutes from the chip. It read all 236 bits, and the lead mark
  as an unknown bit.
- A test of mine that cancelled a task in the middle of `chip.read` left later reads waiting for ever. I could not repeat it
  in a small test, so the cause is open. The test now ends its reader with a flag.

## How to run it

`python -B verif/bench/run.py examples/dcf77` takes 6 minutes. `CLUSTERS=2` adds `elsewhere`, `DCF77_FULL=1` adds
`whole_minute`, and `CHIP=rtl CLUSTERS=2` runs three tests in 3 to 4 minutes.
