# The chip and a real Ethernet PHY, on an Arty A7-35T: test plan

Written on 1 January 2027, before the first load on the board. A result that does not meet its pass condition is a fail,
and is reported as one. A condition changes only by a new commit of this file that says why, before the run it applies
to.

**It has run once, on 1 January 2027, and failed:** [the result](RESULT.md). Nothing else in this file has changed since.

**Changed on 1 January 2027, still before the first load,** after an independent review of the scripts:

| Where | Before | Now | Why |
|---|---|---|---|
| P1 | 12 of 12 stages, or a fail | a third result, "not measured", if the link is too slow for one check of the stage `efpga` | The check needs two readings of the clock of the chip less than 65,536 clocks apart. If USB cannot do that, it says nothing about the chip |
| P4 | no link is a fail | "not measured" if the link never comes and the adapter has had none since the Pi started | Then the cable may not be there |
| P0 to P4 | the whole list of routes is the same | the default routes, the way to the computer with the files of the Pi, and the sources of its file systems are the same. Looked at during every test | A route that comes with the new link changes nothing for the files of the Pi |
| The end | DONE and the IDCODE are right | also, our design does not answer any more | Both are right for our own design too, so they did not show that the FPGA had loaded its flash |
| The end | always JPROGRAM | only if the design in the FPGA is ours | It would erase the design of somebody else |
| Limits | 120, 300, 60, 60 and 420 s | 90, 120, 30, 30 and 240 s, from estimates | With them the run and its end take less than 17 minutes whatever hangs |

**Changed once more on 1 January 2027, still before the first load,** after a second reader:

| Where | Before | Now | Why |
|---|---|---|---|
| OpenOCD | on port 6666, and we spoke to whoever answered there | on a free port, and nothing but one question is sent before our own process has answered with a secret word. If our process has ended, nothing is sent | With an OpenOCD of somebody else on 6666, JPROGRAM and `shutdown` went to theirs |
| The end | `--reset` if the design was ours at the last look | only if our design has answered during this very end | Somebody may have loaded another one since. **The price:** if OpenOCD never opens at the end, our design stays in the FPGA, and the run has failed |
| P2 to P4 | they began with a write to the PHY | they begin with the question whose design it is | Nothing is written into the design of somebody else |
| P1, `CAP` | one edge less than 65,536 clocks wide | as many edges as are needed for a chance of 1 in 64 that a wrong `CAP` passes, 20 at most | With an edge 50,000 clocks wide a wrong `CAP` passed 3 times of 4 |
| `look.py` | what hangs from ssh or tmux | every process of our user that is newer than the last look | A program in the background, `screen` or a terminal of the web was not seen |
| The end | DONE is 1 | DONE is as before the load | A board with an empty flash is not our fail |
| The log | "not measured" had no mark, and no exit status | the mark `N/M`, and `exit N` in the last line | Nobody can take it for a pass, or a cut log for a whole one |

The Arty has an Ethernet PHY, the DP83848J of Texas Instruments, with its management port (MDIO) on two balls of the
FPGA. Our chip writes by MDIO what the PHY offers over the cable, and starts a new negotiation. At the other end of the
cable is a network adapter of a Raspberry Pi. Its chip and its Linux driver are not ours, and `ethtool` says what they
got. So the same value is seen twice: once by our chip, and once by a witness that has no wire to our chip but the
Ethernet cable.

## What is loaded

The frozen RTL of `src/`, unchanged, with two clusters, behind [`top.sv`](top.sv). Built by [`build.sh`](build.sh) with
Yosys 0.64, nextpnr-xilinx 0.9.8 and Project X-Ray.

The bitstream is `quartet-arty-s1.bit`, built from a clean clone of commit 9d2c683. SHA-256:
`91611322288938ad5e93d76a6c09a78256efa4f9daf6a161e7b86c8d82828c24`. Another build of the same commit has another one:
the file begins with the time at which it was made.

It goes into the memory of the FPGA (`openFPGALoader -b arty FILE`). **The flash of the board is never written:** no
script here has the option `-f`, and the balls of the flash are not in the design.

### Timing

The clock is 25 MHz, which is also the clock that the PHY needs. After routing, seed 1 reaches 35.41 MHz: 28.2 ns of the
40 ns, so 11.8 ns are left. Seeds 2 and 3 gave 32.2 and 34.3.

**The tool does not know the speed grade of this part.** The board has an `xc7a35ticsg324-1L`. Project X-Ray has one set
of delays, and nextpnr-xilinx uses it for every grade. It looks like the one of the grade -1: that is our guess, from
the delay of a LUT. The data sheet DS181 says that a -1LI at 0.95 V has the same speed specification as a -1. If both
are wrong, every delay could still be 41 % longer. The tool is not a vendor sign-off and checks no hold times. P0 and P1
are the check on the real part.

## Pins

Sources: `Arty-A7-35-Master.xdc` of Digilent, and sheet 8 of the schematic of the Arty A7, revision E.0.

| Ball | Use | Direction |
|---|---|---|
| E3 | 100 MHz clock of the board | in |
| F16 | MDC, `uio0` of the chip | driven only while it is connected |
| K13 | MDIO, `uio1` of the chip, pulled up on the board with 1.5 kΩ | driven only by an output of the chip that is on |
| G18 | 25 MHz clock of the PHY, which has no crystal on this board | out |
| C16 | reset of the PHY, active low | out |
| H15 | TX_EN, always 0: the PHY never sends a packet of ours | out |
| D17, D18, E17, E18, G17, G14, G16, C17 | COL, RXD0 to RXD3, CRS, RX_DV, RX_ER | in, without a pull |
| H5, J5, T9, T10 | LEDs 4 to 7 | out |
| JTAG | the USB of the board: host port of the chip, and the switches of the wires | |

The eight inputs are there for a reason. The PHY takes its address from the level of five of them at the end of its
reset, and holds them only with weak resistors. The open tools put a pull-down on every ball that a design does not
name, and that could change the address. So they are named, without a pull, and the FPGA keeps their level at the end of
the reset for the test.

Exactly nine balls can drive: `build.sh` counts them in the output of the router and gives no bitstream if there are
others.

## The board, and what we may do there

The board is `pi7` of [ps1.fpgas.online](https://ps1.fpgas.online), a site that offers its boards to everybody, without
an account. Its page gives the login, and recommends an SSH client of one's own and `openFPGALoader -b arty FILE`. It
asks for nothing else.

**Looked at on 1 January 2027, 20:50 GMT, reading only.**

| Board | What we saw | Decision |
|---|---|---|
| `pi3` | somebody is using it | left at once |
| `pi9` | somebody was there 3 minutes before | left at once |
| `pi13` | free, but the driver of its adapter does not say what the partner advertises | no use as a witness |
| `pi7` | no terminal, no program on the board or on the adapter. Another visitor has a folder there | **this one** |

**The cable goes to a second adapter,** not to the port through which the Pi has its files:

- The documentation of the site says that each Pi of an Arty has a second network adapter, on USB, with a cable to the
  Arty.
- The Pi names it `eth-fpga`. It is apart from the port with the root file system: no route goes through it, it has no
  address, and the default route and the root file system (NFS) are on the other one.
- It is up, without a carrier. We need no change of it.

Before the load `run.py` reads how many times the adapter has had a link since the Pi started. If that is 0, the cable
may not be there: see P4.

Linux may do by itself what it does when a cable comes up, such as asking for an address. Nobody answers it: TX_EN is 0.
Even so, the scripts compare three things from before the load with those during every test: the default routes, the way
to the computer that has the files of the Pi (`ip route get`), and the sources of its network file systems. If one has
changed, the PHY goes into reset, which takes the link down, and the tests stop.

## Rules for every run

1. **Look again right before the load** with [`pi/look.py`](pi/look.py): terminals, tmux, programs on the board or the
   adapter (`tcpdump` too), every process of our user that is not in our own login, wherever it hangs, and the dates in the
   home folder, against the last look, whose time is given in UTC. **If anything has changed, nothing is loaded**, and a
   person decides. `run.py` does the same look itself and refuses to start. At the last look there were 28 older logins
   without a terminal and without a program that we know: they are counted and printed, and only what is newer is a
   reason to leave.
2. On the Pi we only read: `ethtool NAME`, `ip` and files of `/sys` and `/proc`. No `sudo`, no `ethtool -s`, no `ip link
   set`. [`pi/host.py`](pi/host.py) has a list of the commands that it may call.
3. The folder of the other visitor is neither opened nor listed.
4. No Reset on the page of the board, because it would delete that folder. The end is the one below.
5. No shared session, no key of ours, nothing private on the screen or in the name of a file. Of other people the
   scripts print only numbers: no name, no command line, no file.
6. One run. No condition changes on the way, and there is no second try.
7. The log is copied to our computer while the run goes, every 10 s, and once more at the end, also that of a run that
   fails.

## The run

Every command goes through `ssh` without a terminal: a terminal of ours would be one more in the look.

```sh
tar -xzf quartet-acorn.tar.gz && cd quartet-acorn
sha256sum ../quartet-arty-s1.bit
python3 fpga/arty/pi/look.py --since "2027-01-01 20:50"
# only if it ends with "nobody is here, and the adapter is the right one":
python3 fpga/arty/pi/run.py --bit ../quartet-arty-s1.bit --since "2027-01-01 20:50" --out ../quartet-log --detach ../quartet-run.out
```

`look.py` prints the time of the Pi, in its zone and in UTC. A `--since` in the future is refused, because it would hide
everybody. `run.py` looks first, and then goes on in the background in a session of its own.

### The end

It always comes, also after a fail, an exception, a time limit, a full disk or a signal to stop:

1. MDC and MDIO released. If P3 or P4 had begun, register 4 is back at `01E1` with a new negotiation.
2. **Is the design in the FPGA ours?** Our registers answer `AC07` in the JTAG instruction USER2. If they do not, the
   log says "not ours, left alone", and nothing is done to the FPGA: nothing of ours was loaded, or somebody else has
   loaded something, or the board had no power. If a load of ours had begun, the run fails. A load of ours that breaks
   off leaves the FPGA empty, and it stays so until the next load or power-up.
3. If it is ours, the FPGA loads again the design of the flash of the board: the instruction JPROGRAM over JTAG, which
   writes nothing. After 10 s without questions **our registers must not answer any more**, DONE must be as it was before
   the load and the IDCODE that of an XC7A35T. This also ends the clock of the PHY.
4. If OpenOCD does not start or does not answer, it is ended (our own process, by its number) and steps 2 and 3 are
   tried once more. If that fails too, `openFPGALoader -b arty --reset`, which does the same as JPROGRAM by another
   program, runs **only if our registers have answered `AC07` during this end**. The run has then failed, because nobody
   has seen the result. If nobody could ask whose design it is, it is left alone: ours may stay, and the run has failed.
5. `openFPGALoader -b arty --detect`. OpenOCD takes the first port of the USB from the serial driver and does not give
   it back; openFPGALoader does. `/dev/ttyUSB0` and `/dev/ttyUSB1` must be there as they were before the load.
6. The routes and the file systems must be as at the start.

Then, by hand: the log is copied, and our files are deleted **by their names, without a wildcard**:
`quartet-acorn.tar.gz`, `quartet-arty-s1.bit`, `quartet-run.out` and the folders `quartet-acorn` and `quartet-log`.
Nothing else is deleted.

What we do not put back: the PHY has its values of reset only after its next reset, and the kernel log of the Pi has the
lines of our links.

### If the run is cut in the middle

| What is cut | How the board is left | What we do |
|---|---|---|
| Our connection | The run goes on by itself (`--detach`) and ends as above, in 17 minutes at most, by its limits | Connect again, wait for `exit N`, the last line of `quartet-log/*/run.txt`, copy the log |
| **Another visitor presses Reset on the page of the board** | The Pi starts again from its first state: our files, our log and the run are gone. The check of the site at the start then loads the Arty and leaves a design of its own there, a bridge to the flash. So our design is gone too | Nothing: there is nothing of ours to put back, and no `--finish`. We do not fight for the board. What we have is the copy of the log of at most 10 s before, and the run counts as cut |
| **Another visitor loads a design** | Theirs is in the FPGA | The next test fails, and the end leaves it alone |
| The program is killed | Our design stays in the memory of the FPGA. The PHY may have another set of abilities, and the link may be up. Nothing is in the flash | `pi/look.py` first. An `openocd` with our lines for the adapter may be left: it is ours, and is ended by its number. If nobody has come, `python3 fpga/arty/pi/run.py --finish`, which is only the end. No second run |
| The same, and somebody has come | the same | Nothing: their own load replaces our design. We say so in the result |
| The power of the board | The FPGA loads its flash by itself | The run fails at its next step. `--finish`, and the log |
| The Pi does not come back | as it was at that moment | We tell the owners of the site |

## Tests

[`pi/run.py`](pi/run.py) runs them in this order, with one log. If one fails, no later one runs. The only exception is
P1: it is about the chip alone, and the others say something also without it. "All passed" needs P1 too. A route that
changes stops everything, in P1 too.

A test has one of three results: passed, failed, or **not measured**. The last one is neither of the other two, is
reported as what it is, and the run is then not "all passed".

| Test | Limit | Negative control |
|---|---|---|
| P0 load and host port | 90 s | before the load the chip does not answer |
| P1 self-test | 120 s | told that the clock is 60 MHz, stage `deadline` fails |
| P2 who is there | 30 s | with MDC and MDIO released nobody answers |
| P3 register 4, all sets | 30 s | the same write to address 2 changes nothing |
| P4 eight rounds over the cable | 240 s | a write without a new negotiation is not seen; with an empty set there is no link |

Where the limits come from. A command to OpenOCD takes 0.3 to 0.8 ms on this Pi: that is a guess, nobody has measured
it.

- P0: 10 s of waiting, 4 s for the load and a few starts of OpenOCD, about 20 s.
- P1: the self-test sends 31,354 commands with 3.7 Mbit, counted on the model of the chip. At 0.83 ms and 1 MHz that is
  26 + 4 = 30 s. With 120 s a command could take 3.7 ms.
- P2 and P3: about 1,000 commands each, 1 to 2 s.
- P4: a link takes 4 to 5 s, so about 70 s. If each wait took all the time that it may, 197 s.
- All together: 510 s for the tests, 35 s after each one to put the PHY back and end OpenOCD, and 277 s for the end.
  That is 962 s, less than the 17 minutes (1,020 s) above.

A test whose negative control did not run has failed.

### P0: load and host port

**Pass:** the FPGA is an XC7A35T; the SHA-256 of the file on the Pi is the one above; openFPGALoader ends well; DONE is
1; the chip says 25 MHz, ID `5112` and SIZE `0102`; its time advances at 25 MHz within 0.5 % over 10 s of the clock of
the Pi; the routes of the Pi are as before the load. That is looked at here and during all the tests that follow,
because the link may already be up.

### P1: self-test

`sw/demo_board/selftest.py` with the pins of the chip driven and read through JTAG, the PHY released. **Pass:** 12 of 12
stages.

**What a link that is too slow means.** The stage `efpga` reads the time of the chip, moves a pin, reads the time again,
and expects `CAP`, the time of that edge, in between. `CAP` has 16 bits and comes round every 65,536 clocks, 2.62 ms at
25 MHz. The clocks between the two times are the **span**. Any `CAP` inside it looks right, so a wrong one passes one edge
with a chance of span / 65,536.

**The rule, fixed before the run.** In each line unit the test makes more edges until all of them together leave a
chance of 1/64 or less, and 20 at most. All of them must be right: one wrong `CAP` is a fail. An edge with a span of a
whole turn says nothing and does not count. If 20 edges do not reach 1/64, `CAP` is **not measured**, and so is P1,
unless another check fails. For equal spans that is the case **above 53,000 clocks, 81 % of a turn**
(0.81<sup>20</sup> = 1/64).

Why not one edge and a limit of 1/8 of a turn, which has been proposed: between the two times there are four commands to
OpenOCD, and with 0.05 ms for each one the span is already 11,900 clocks, 18 % of a turn. P1 would never be measured.
Three edges of 18 % say more than one of 12 %. Each edge waits for one read more than the last one, so that the edges do not
come in a steady rhythm, in which a `CAP` that is stuck could be right again and again.

The log has for the stage how many edges there were, the shortest and the longest span in clocks and as a part of the
turn, and the chance that was reached. On the C++ model of the chip, with the same time for each command:

| Time of a command | Longest span | Edges | Result |
|---|---|---|---|
| 0.05 ms | 11,892, 18 % | 3 | measured |
| 0.1 ms | 16,892, 25 % | 4 | measured |
| 0.2 ms | 26,892, 41 % | 5 | measured |
| 0.3 ms | 36,892, 56 % | 8 | measured |
| 0.4 ms | 46,892, 71 % | 13 | measured |
| 0.45 ms | 51,892, 79 % | 18 | measured |
| 0.5 ms | 56,892, 86 % | 20 | not measured |

Our guess for this Pi is 0.3 to 0.8 ms, so "not measured" is a likely result. The edges that are added are at most about
3,500 commands more, 3 s.

**What it does not see:** a `CAP` that is always wrong by less than the span. The simulation of the RTL checks that one.

### P2: who is there

MDC is 2.5 MHz here and in the next tests. **Pass:**

- The level of the five address balls at the end of the reset was `00001`.
- Register 2 is `2000`, 100 times of 100.
- Register 3 is the same 100 times, and its bits 15 to 4 are `5C9` or `5CA`.
- Of the 32 addresses only 1 answers, and bits 4 to 0 of register 25 (PHYCR) say 1.

**Register 3, decided before the run.** The data sheet says `5C90`. Bits 15 to 10 belong to the OUI, 9 to 4 are the
model, 3 to 0 the revision. The revision is printed and not judged: it changes from one lot of the part to another, and
says nothing about our MDIO. Two models are accepted: the Linux driver `dp83848.c` knows `20005C90` as the part of
National Semiconductor and `20005CA0` as the one of Texas Instruments, and we cannot see which one is on this board. A
[public log](https://github.com/takasehideki/zenoh_zephyr_litex) of another Arty A7 has `20005C90`.

### P3: register 4, all sets

Register 4 (ANAR) is what the PHY offers. Six of its bits matter here: 10BASE-T half and full, 100BASE-TX half and full,
pause and asymmetric pause. **Pass:** after a reset it reads `01E1`; all 64 sets of the six bits, in an order of seed
3101, are written and read back equal.

### P4: eight rounds over the cable

After a reset of the PHY the link has to come by itself. If it does not, and the adapter has had no link since the Pi
started, P4 is "not measured": the cable may not be there. If it had one before, P4 has failed. Then eight rounds. In
each one the Pi draws a set of the six bits with its own source of random numbers, with one mode at least and never the
last set again. There is no seed, so nobody can know the sets before; the log has them. Our chip writes the set into
register 4 and starts a new negotiation (bit 9 of register 0).

**Pass, in each round:**

1. The link comes up once more, in 15 s at most, and `ethtool` knows its speed. It is up before each round, so it goes
   down first. In the last negotiation, after the empty set, it is down before.
2. **`ethtool` says that the partner of the Pi advertises exactly the set that our chip wrote.**
3. Our chip reads register 4 back, equal.
4. Register 5 has, in the same six bits, what `ethtool` says that the Pi advertises, whatever that is.
5. Register 1 says link and negotiation complete, in 3 s at most. It is read twice at least: its link bit remembers a
   loss until the first read, and the PHY may see the link later than the Pi.
6. The speed that `ethtool` gives is the best one that both offer.

**In which sets the link must come.** The adapter offers the four modes of 10 and 100 Mbit/s. So with one mode at least
there is always a common one, and the link must come in the eight rounds. **The only set in which it must not come is
the one without a mode**, and it is the second control.

**Controls, after the rounds:**

1. A new set is written without a new negotiation. 5 s later the Pi must still see the old one, without a change of its
   carrier.
2. The empty set, with a new negotiation: the link must go in 5 s, and not be there for 10 s more.

**The last round** writes `01E1`, the value of reset, and the Pi must see it.

### What it does not show

- No packet goes over the cable: MDIO is the management port of the PHY, and TX_EN stays 0.
- It is one PHY on one board, with MDC at 2.5 MHz.
- `ethtool` shows six bits of the word. The other ten are read back only by our chip.

## Already checked without the board

[`sim/run.py`](sim/run.py), Icarus and cocotb: P2, P3 and P4 as they run on the Pi, on `top.sv` behind a TAP, with a
model of the PHY and a small `ethtool` that says what the partner of the model got.

- **The author of the model is not the author of the test.** It was written from the data sheet and [a page with the
  ports](sim/PHY_MODEL.md), without a look at our program. It counts broken rules (setup and hold of MDIO, preamble, two
  drivers, a short reset): none in P2, P3 and P4.
- Each of its six faults fails its test:

| Fault of the model | Seen by |
|---|---|
| The new negotiation is ignored | P4 |
| The old word is sent after a write | P4 |
| Two bits change places on the way to the partner | P4 |
| It answers at address 0 | P2 |
| The last bit of a read is wrong | P2 |
| Writes are ignored | P3 |

- Without a cable P4 stops before its first round, and if the routes change the PHY goes into reset.
- After the load MDC and MDIO are released, and a wrong level of an address ball is noticed.
- [`pi/test_host.py`](pi/test_host.py): the texts of `ethtool` for all 64 sets; four wrong adapters, each one refused;
  three harmless changes of the routes and four others; 12 lists of processes with and without visitors, among them those
  that a second reader could hide; the time in UTC; the archive has only files that git tracks.
- [`pi/test_run.py`](pi/test_run.py): the whole `run.py` on [a board, a PHY and a Pi without hardware](pi/fake.py), with
  the proportions of the real times (5 ms for an operation over MDIO, 1.5 s of silence before a negotiation). 24 ways
  for a run to go; seven errors of the script that two reviews found, put back and noticed; a full disk; a visitor who loads
  at 97 different moments, and at 135 when OpenOCD does not open at the end, and keeps the design each time; and every step
  that can hang, hanging alone, with all that follow, or just not hanging, 1,540 in all. The end always came.
- [`pi/test_ocd.py`](pi/test_ocd.py): real processes that hang in the place of OpenOCD, each one ended in time; and the
  OpenOCD of a visitor on our port, which gets one harmless question at most and lives. With the old code back it got
  JPROGRAM and `shutdown`.
- [`sim/test_usb.py`](sim/test_usb.py): the table of P1. A `CAP` at random, stuck at 0 or one edge old, at 0.1 and 0.4 ms:
  with one edge it passes 10 to 36 times of 50, with the rule above once at most.
- [`pi/look.py`](pi/look.py) in a Linux container: an open terminal, an attached tmux, a `tcpdump`, a new login by ssh, a
  program in the background and a newer folder of others are each noticed.
- With a real OpenOCD 0.12 on the simulation (`OPENOCD=1`): the line of Tcl of P1, and JPROGRAM and
  BYPASS, which have no effect there: our design still answers, and that is seen. It also takes
  the lines for the USB chip of the Arty, and stops because there is none here.

**Not checked before the run:** JTAG over the USB of the Arty, and its speed, which decides whether P1 can measure all;
the read of DONE and JPROGRAM on a real FPGA; the lines of `ethtool` about the partner on this adapter (we have them
from the source of its driver, because without a carrier it does not print them); whether the adapter notices a new
cable by itself; the routes to the pads, which the timing report leaves out.
