# The run on the Arty: failed

One run, on 1 January 2027 from 23:18:23 to 23:19:59 UTC, on one Arty A7-35T, by [the plan](PLAN.md) that was public before it
(commit b68da38 of the public repository). Scripts of commit f82de55, bitstream
`91611322288938ad5e93d76a6c09a78256efa4f9daf6a161e7b86c8d82828c24`. Nothing was changed on the way, and there was no second try.

**4 of 5 tests passed and P4 failed, so the run has failed.** In P4 one condition of six failed, in all eight rounds: register 5
of the PHY does not have what `ethtool` says that the Pi advertises. They differ in one bit, pause.

| Test | Result | What was measured |
|---|---|---|
| P0 load and host port | passed | DONE 1, 25 MHz, ID `5112`, SIZE `0102`. 25,000,478 clocks a second over 10 s of the clock of the Pi |
| P1 self-test | passed | 12 of 12 stages. `CAP` was measured: 16 edges, spans of 18,799 to 29,551 clocks (28 to 45 % of a turn), and a chance of 0.014 that a wrong one passes. The limit was 1/64 = 0.0156 |
| P2 who is there | passed | Address 1 and no other. Register 2 is `2000` and register 3 is `5C90`, 100 times of 100 |
| P3 register 4, all sets | passed | 64 of 64 sets come back |
| P4 eight rounds over the cable | **failed** | See below |
| The end | as planned | Our design does not answer any more, DONE and the IDCODE as before the load, the serial ports and the routes too |

All the negative controls were noticed.

## P4

| Condition | Rounds |
|---|---|
| 1. The link comes | 8 of 8 |
| 2. `ethtool` says that the partner of the Pi advertises exactly the set that our chip wrote | 8 of 8 |
| 3. Our chip reads register 4 back, equal | 8 of 8 |
| **4. Register 5 has what `ethtool` says that the Pi advertises** | **0 of 8** |
| 5. Register 1 says link and negotiation complete | 8 of 8 |
| 6. The speed is the best one that both offer | 8 of 8 |

The sets were drawn by the Pi during the run: `100`, `D00`, `CC0`, `5E0`, `C40`, `CC0`, `840` and `140`. The controls: a set written
without a new negotiation was not seen by the Pi, and with an empty set there was no link for 10 s. At the end register 4 was
`01E1` again, and the Pi saw it.

So what our chip writes by MDIO arrived at the other end of the cable each time, and a chip and a driver that are not ours said
it. The way back does not agree with them.

## Why condition 4 failed

**What the log shows.** Register 5 was `C5E1` in all eight rounds. In the six bits that count that is 10 and 100 Mbit/s, half and
full duplex, and pause. Each time `ethtool` said the same four modes, and `Advertised pause frame use: No`. So five bits of six
agree, and bit 10, pause, does not.

**What the source of Linux says.** The adapter is an AX88179 of ASIX. Its driver does not work out this line: it reads register 4
of the PHY inside the adapter and translates the bits, and pause is one of them (`mii_ethtool_get_link_ksettings()` in
`drivers/net/mii.c`). We read the source of the branch 6.18 for the Raspberry Pi, not the one of the exact kernel of this Pi.

**What we infer.** Our chip probably read bit 10 as it was in the PHY. In P3 it read the same bit of register 4 right in all 64 sets,
32 times as 0 and 32 times as 1, and `C5E1` was the same in the eight rounds. But nobody else has read register 5, so there is no
witness for it.

**What is a guess.** The PHY of the adapter offers pause on the cable although its register 4 does not say so. We have not found a
document about it. To know it, another partner is needed whose offer is known, or a look at the pulses on the cable.

**What was wrong in the plan.** Condition 4 took for granted that what `ethtool` says about the adapter itself is what the adapter
sends. Our model of the partner did that, so no simulation could show it. The condition was ours and public, it was not met, and
the result stays a fail.

## Other things that were seen

- A link took about 2 s. The plan had guessed 4 to 5.
- The stage `efpga` of P1 took 22 s of the 28 of the self-test.
- Four commands to OpenOCD fit in a span, so one took about 0.2 to 0.3 ms with its bits. The guess of the plan was 0.3 to 0.8.

## The board afterwards

Looked at again at 23:20 UTC: nobody had come. Our files were deleted by their names, and the list of the home folder is the one of
before the run, but for the time of the folder itself. Nothing was written into the flash: the scripts have no way to do it. What is left: the counters of
the adapter went from 2 links to 13, and the kernel log of the Pi should have the lines of our links: we did not read it.

## The log

[`results/run1.txt`](results/run1.txt) is the whole log but for one line, how many older logins there were on the Pi, which is about other
people. `/dev/ttyUSB0` and `/dev/ttyUSB1` are the two ports of the USB of the board.
