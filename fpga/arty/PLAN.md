# The chip and a real Ethernet PHY, on an Arty A7-35T: test plan

Written on 1 January 2027, before the first load on the board. A result that does not meet its pass condition is a fail,
and is reported as one. A condition changes only by a new commit of this file that says why, before the run it applies
to.

The Arty has an Ethernet PHY, the DP83848J of Texas Instruments, with its management port (MDIO) on two balls of the
FPGA. Our chip writes by MDIO what the PHY offers over the cable, and starts a new negotiation. At the other end of the
cable is a network adapter of a Raspberry Pi. Its chip and its Linux driver are not ours, and `ethtool` says what they
got. So the same value is seen twice: once by our chip, and once by a witness that has no wire to our chip but the
Ethernet cable.

## What is loaded

The frozen RTL of `src/`, unchanged, with two clusters, behind [`top.sv`](top.sv). Built by [`build.sh`](build.sh) with
Yosys 0.64, nextpnr-xilinx 0.9.8 and Project X-Ray.

The bitstream is `quartet-arty-s1.bit`, built from a clean clone of commit 9d2c683. SHA-256:
`91611322288938ad5e93d76a6c09a78256efa4f9daf6a161e7b86c8d82828c24`. Another build of the same commit has another one: the file
begins with the time at which it was made.

It goes into the memory of the FPGA (`openFPGALoader -b arty FILE`). **The flash of the board is never written:** no
script here has the option `-f`, and the balls of the flash are not in the design.

### Timing

The clock is 25 MHz, which is also the clock that the PHY needs. After routing, seed 1 reaches 35.41 MHz: 28.2 ns of the
40 ns, so 11.8 ns are left. Seeds 2 and 3 gave 32.2 and 34.3.

**The tool does not know the speed grade of this part.** The board has an `xc7a35ticsg324-1L`. Project X-Ray has one set
of delays, and nextpnr-xilinx uses it for every grade. It looks like the one of the grade -1: that is our guess, from
the delay of a LUT. The data sheet DS181 says that a -1LI at 0.95 V has the same speed specification as a -1. If both
are wrong, every delay could still be 41 % longer. The tool is not a vendor sign-off and checks no hold times. P0
and P1 are the check on the real part.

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

Linux may do by itself what it does when a cable comes up, such as asking for an address. Nobody answers it: TX_EN is 0.
Even so, the scripts compare the routes and the root file system from before the load with those after each link. If
they have changed, the PHY goes into reset, which takes the link down, and the tests stop.

## Rules for every run

1. **Look again right before the load** with [`pi/look.py`](pi/look.py): terminals, tmux, programs on the board or the
   adapter (`tcpdump` too), and the dates in the home folder, against the last look. **If anything has changed, nothing
   is loaded**, and a person decides. `run.py` does the same look itself and refuses to start.
2. On the Pi we only read: `ethtool NAME`, `ip` and files of `/sys` and `/proc`. No `sudo`, no `ethtool -s`, no `ip link
   set`. [`pi/host.py`](pi/host.py) has a list of the commands that it may call.
3. The folder of the other visitor is neither opened nor listed.
4. No Reset on the page of the board, because it would delete that folder. The end is the one below.
5. No shared session, no key of ours, nothing private on the screen or in the name of a file.
6. One run. No condition changes on the way, and there is no second try.
7. The log is copied, also that of a run that fails.

## The run

Every command goes through `ssh` without a terminal: a terminal of ours would be one more in the look.

```sh
tar -xzf quartet-acorn.tar.gz && cd quartet-acorn
sha256sum ../quartet-arty-s1.bit
python3 fpga/arty/pi/look.py --since "2027-01-01 20:50"
# only if it ends with "nobody is here, and the adapter is the right one":
setsid nohup python3 fpga/arty/pi/run.py --bit ../quartet-arty-s1.bit --since "2027-01-01 20:50" --out ../quartet-log >../quartet-run.out 2>&1 &
```

### The end

It always comes, also after a fail, an exception, a time limit or a signal to stop:

1. MDC and MDIO released. If P3 or P4 had begun, register 4 is back at `01E1` with a new negotiation.
2. The FPGA loads again the design of the flash of the board: the instruction JPROGRAM over JTAG, which writes nothing.
   After 10 s without questions, DONE must be 1 and the IDCODE that of an XC7A35T. This also ends the clock of the PHY.
3. `openFPGALoader -b arty --detect`. OpenOCD takes the first port of the USB from the serial driver and does not give
   it back; openFPGALoader does. `/dev/ttyUSB0` and `/dev/ttyUSB1` must be there.
4. The routes and the root file system must be as at the start.

Then, by hand: the log is copied, and our files are deleted **by their names, without a wildcard**:
`quartet-acorn.tar.gz`, `quartet-arty-s1.bit`, `quartet-run.out` and the folders `quartet-acorn` and `quartet-log`.
Nothing else is deleted.

What we do not put back: the PHY has its values of reset only after its next reset, and the kernel log of the Pi has the
lines of our links.

### If the run is cut in the middle

| What is cut | How the board is left | What we do |
|---|---|---|
| Our connection | The run goes on by itself (`setsid`, `nohup`) and ends as above, in 17 minutes at most by its limits | Connect again, wait for the line `summary` of `quartet-log/*/run.txt`, copy the log |
| The program is killed | Our design stays in the memory of the FPGA. The PHY may have another set of abilities, and the link may be up. Nothing is in the flash | `pi/look.py` first. An `openocd` with our lines for the adapter may be left: it is ours, and is ended by its number. If nobody has come, `python3 fpga/arty/pi/run.py --finish`, which is only the end. No second run |
| The same, and somebody has come | the same | Nothing: their own load replaces our design. We say so in the result |
| The power of the board | The FPGA loads its flash by itself | The run fails at its next step. `--finish`, and the log |
| The Pi does not come back | as it was at that moment | We tell the owners of the site |

## Tests

[`pi/run.py`](pi/run.py) runs them in this order, with one log. If one fails, no later one runs. The only exception is
P1: it is about the chip alone, and the others say something also without it. "All passed" needs P1 too.

| Test | Limit | Negative control |
|---|---|---|
| P0 load and host port | 120 s | before the load the chip does not answer |
| P1 self-test | 300 s | told that the clock is 60 MHz, stage `deadline` fails |
| P2 who is there | 60 s | with MDC and MDIO released nobody answers |
| P3 register 4, all sets | 60 s | the same write to address 2 changes nothing |
| P4 eight rounds over the cable | 420 s | a write without a new negotiation is not seen; with an empty set there is no link |

A test whose negative control did not run has failed.

### P0: load and host port

**Pass:** the FPGA is an XC7A35T; the SHA-256 of the file on the Pi is the one above; openFPGALoader ends well; DONE is
1; the chip says 25 MHz, ID `5112` and SIZE `0102`; its time advances at 25 MHz within 0.5 % over 10 s of the clock of
the Pi; the routes of the Pi are as before the load, because the link may already be up.

### P1: self-test

`sw/demo_board/selftest.py` with the pins of the chip driven and read through JTAG, the PHY released. **Pass:** 12 of 12
stages.

Before this plan, its stage `efpga` was changed: it reads the time right after the edge, before `CAP` and not after it.
`CAP` has 16 bits and comes round in 2.6 ms at 25 MHz, and USB is slower than the JTAG of the Acorn. The window in which
`CAP` has to be is now shorter, so the stage is stricter.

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

After a reset of the PHY the link has to come by itself. Then eight rounds. In each one the Pi draws a set of the six
bits with its own source of random numbers, with one mode at least and never the last set again. There is no seed, so
nobody can know the sets before; the log has them. Our chip writes the set into register 4 and starts a new negotiation
(bit 9 of register 0).

**Pass, in each round:**

1. The link goes down and comes back in 15 s at most.
2. **`ethtool` says that the partner of the Pi advertises exactly the set that our chip wrote.**
3. Our chip reads register 4 back, equal.
4. Register 5 has, in the same six bits, what `ethtool` says that the Pi advertises, whatever that is.
5. Register 1 says link and negotiation complete. It is read twice: its link bit remembers a loss until the first read.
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
- [`pi/test_host.py`](pi/test_host.py): the texts of `ethtool` for all 64 sets, and four wrong adapters, each one
  refused.
- [`pi/test_run.py`](pi/test_run.py): 14 ways for a run to go, without a board. Somebody is there or the adapter is
  wrong: nothing is done. Another FPGA or another SHA-256: nothing is loaded. After every fail the end comes.
- [`pi/look.py`](pi/look.py) in a Linux container: an open terminal, an attached tmux, a `tcpdump` and a newer folder of others are each noticed.
- OpenOCD 0.12 takes the lines for the USB chip of the Arty, and stops because there is none here.

**Not checked before the run:** JTAG over the USB of the Arty, and its speed; the read of DONE and JPROGRAM on a real
FPGA; the lines of `ethtool` about the partner on this adapter (we have them from the source of its driver, because
without a carrier it does not print them); whether the adapter notices a new cable by itself; the routes to the pads,
which the timing report leaves out.
