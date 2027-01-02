# Specification

Version 1.2, 1 January 2027. Frozen since 1.0, 31 December 2026: every change gets a new version and a line in section 15.

This is the contract between the people and agents who write the hardware, the reference model, the assembler, the protocols
and the tests. Each one works from this text and from the port lists in [`src/`](../src), without asking the others. If two of
them read it differently, the fault is here. The reasons behind the design are in [architecture.md](architecture.md).

## 1. Words and conventions

- **Clock c** is the time between rising edge c and rising edge c + 1. A register "in clock c" is its output during that
  time. "At the end of clock c" is rising edge c + 1.
- A **word** has 16 bits. Bit 0 is the lowest. Addresses count words. Arithmetic wraps.
- A register bit that is not described reads 0 and ignores writes. Program words may have any value in the bits marked `-`:
  the chip ignores them and the assembler writes 0.
- `N_CLUSTER` is 1 or 2, and `N_LUT` is the number of LUTs of each eFPGA. Both are fixed when the chip is made.

**Structure.** The chip has a host port, a pin matrix, a time base and `N_CLUSTER` identical clusters. A cluster has four
threads, a program memory and a data memory of 1024 words each, and two line units. Threads 0 and 1 are paired with line
unit 0, threads 2 and 3 with line unit 1.

**Everything a program names is relative to its thread:** its page of data memory, its line unit, its partner. So one binary
runs in any thread. Only the pins are fixed when the program is assembled.

## 2. Time

`TIME` is a 32-bit counter. It is 0 in the first clock after reset, adds one every clock and never stops. In every cluster,
**the thread that executes in a clock is `TIME mod 4`**. So each thread executes one instruction every four clocks, always in the
same clocks, whatever the others do.

- **Inputs** go through two flip-flops. In clock c the programs and the line units see the level that the pin had at rising
  edge c − 1.
- **Outputs** come from flip-flops. An action performed in clock c reaches the pin at the end of clock c.
- **Loads.** `ld` in clock c returns the value in clock c. The next instruction of the thread can use it. This also holds for the
  memories, although their data comes out of them one clock later.
- **Stores, flags and signals** made in clock c are visible from clock c + 1, also to the thread that executes then.
- **Reaction.** From the rising edge that samples a pin until an output changes, a line unit needs 2 clocks and a thread 6 to 9
  (`waitp` and then `hi`).

## 3. Threads

State of a thread t: program counter `pc` (10 bits, it wraps), registers `r0` to `r7`, flags `z` and `n`, `deadline` (16 bits) with its bit
`stale` (section 4), and one **pending action** (valid, pin, level, enable). `r6` is the output shift register and is also called `osr`. `r7` is the input
shift register, `isr`. Both are normal registers for the rest of the instructions.

**Running and halted.** The host starts and stops threads with the register `RUN`. In a clock in which `RUN[t]` is 0, `pc` is `t × 0x100`,
there is no pending action (dropping it is not an error) and no action of the thread is performed. Registers, flags, `deadline` and `stale` keep
their values, except that `stale` can still become 1. The instruction of clock c was fetched in clock c − 2, and it executes only if `RUN[t]` is 1 in the clocks c − 2, c − 1 and c.
An instruction that executes always completes.

**Holding.** An instruction that waits does nothing in clock c except staying: `pc` does not change and it executes again in
clock c + 4.

**Flags.** Only these instructions change them:

- `add sub and or xor not shl shr par addi andi tsti` set `z` if the result is 0 and `n` to bit 15 of the result.
- `cmp cmpi` set `z` if both numbers are equal and `n` if d is lower than the other one, both taken **without sign**. After `add d, s`, `cmp d, s` leaves
  the carry in `n`.
- `waitp tstp waite teste`, when they finish, set `z` if the condition was **not** met and clear `n`.

## 4. Instructions

`d` is the register in bits 11:9 and `s` the register in bits 8:6. `off` is a signed 9-bit distance from the address of
the instruction itself. `imm8` and `imm6` are numbers without sign, and the high bits are 0. Only `addi` and `off` have a sign. `D` is
`TIME[15:0] − deadline` as a signed 16-bit number: **the deadline is due when `D ≥ 0`, or when it is stale.**

**Stale deadlines.** With 16 bits, a deadline of 40,000 clocks ago looks like one of 25,536 clocks ahead. So every thread has a bit `stale`. In
each of its clocks (`TIME mod 4 = t`), also when it holds or is halted, `stale` becomes 1 if `D` ≥ `0x7FFC`. Only `sync` and `at` clear it, and they win.

| Op | Bits 11:0 | Instruction | Effect |
|---|---|---|---|
| 0 | `0000 --------` | `nop` | Nothing |
| | `0001 mask8` | `signal mask` | Raises mailbox flags of threads of this cluster (section 8) |
| | `0010 ------mm` | `notify mask` | Raises the host events `2t` and `2t + 1` |
| | `0011 mask8` | `signalx mask` | The same as `signal`, in the other cluster |
| 1 | `ddd 0 imm8` | `ldi d, imm` | d = imm |
| | `ddd 1 imm8` | `ldih d, imm` | High byte of d = imm, the low byte stays |
| 2 | `ddd 0 imm8` | `addi d, imm` | d = d + imm, signed |
| | `ddd 1 imm8` | `andi d, imm` | d = d AND imm, high byte 0 |
| 3 | `ddd sss -- fn4` | `add sub and or xor d, s` | fn 0 to 4: d = d op s |
| | | `not shl shr d, s` | fn 5: d = NOT s. fn 6, 7: d = s shifted one bit, a 0 enters |
| | | `mov swap d, s` | fn 8: d = s. fn 9: d = s with its bytes exchanged |
| | | `par d, s` | fn A: d = 1 if s has an odd number of ones, else 0 |
| | | `now d`, `nowh d` | fn B: d = `TIME[15:0]`. fn C: d = the high half that `TIME` had four clocks ago |
| | | `cmp d, s` | fn D: compares d with s, without sign. No register changes |
| | | `own d, s` | fn E: d = `t × 0x100` + low byte of s, an address in the page of the thread |
| | | `ror4 d, s` | fn F: d = s rotated four bits to the right |
| 4 | `ccc off` | `jmp bz bnz bn bnn bdue bndue` | c = 0 to 6: jump always, z, not z, n, not n, due, not due |
| | `111 sss ------` | `jr s` | pc = low 10 bits of s |
| 5 | `ddd off` | `djnz d, label` | d = d − 1. Jumps if the result is not 0 |
| 6 | `pppp m t c q kkkk` | `out p` | Sends the next bit of `r6` to pin p and shifts `r6` |
| 7 | `pppp m - c q kkkk` | `in p` | Shifts the level of pin p into `r7` |
| 8 | `pppp v e t x kkkk` | `hi lo z p` | Pin p: level v, enable e. High is 1 1, low 0 1, released 1 0 |
| 9 | `pppp v w o -----` | `waitp p, v`, `tstp p, v` | Waits until pin p has level v. `w`: gives up when due. `o`: does not wait |
| A | `ddd 00 -------` | `waitt d` | Waits until due, then deadline = deadline + d |
| | `ddd 01 -------` | `sync d` | deadline = `TIME[15:0]` + d, with d from 0 to 32,767. A larger d is added the same way, and from 32,773 on it gives a deadline that has already passed |
| | `ddd 10 -------` | `at d` | deadline = d |
| B | `ddd sss imm6` | `ld d, address` | Section 5 |
| C | `ddd sss imm6` | `st d, address` | Section 5 |
| D | `ddd 0 imm8` | `cmpi d, imm` | Compares d with imm, without sign |
| | `ddd 1 imm8` | `tsti d, imm` | Flags of d AND imm |
| E | `ddd off` | `jal d, label` | d = address of the next instruction, and jumps |
| F | `g o h w mask8` | `waite`, `teste` | Waits for any of these flags and clears those that it found (section 8) |

Two encodings are not in the table: op 0 with bits 11:8 above 3, and op A with bits 8:7 = 11. They do nothing and set the error flag
`illegal`. If the condition and the end of the time come together in `waitp` or `waite`, the condition wins.

**`out` and `in`.** With `m` = 1 the first bit is the highest: `out` sends bit 15 and shifts left, `in` enters at bit 0 and
shifts left. With `m` = 0 the first bit is the lowest: `out` sends bit 0 and shifts right, `in` enters at bit 15 and shifts right.
`q` moves four bits instead of one, on the four pins whose number starts with the same two bits as p. The highest pin has the
highest bit. `c` moves a clock pin k in the same clock: **`out` takes it low and `in` takes it high**. So the data changes with the falling
edge and is read before the rising one: `in` in clock c takes the level of rising edge c − 1, two clocks before its clock pin goes up. For the
opposite polarity, invert the pin in the pin matrix. If k is also one of the data pins, the clock wins. The bits that enter `r6` are 0.
Data and clock carry enable 1. `r6` shifts when the instruction executes, also if the pin belongs to others or the action is timed.

**`hi`, `lo` and `z`.** With `x` = 1, pin k gets the opposite level and the same enable, for differential pairs. If k is p, the opposite level wins.

**Time stamps.** `now` followed at once by `nowh` gives a coherent 32-bit time, because the second runs exactly four clocks later.

### Timed actions

`t` = 1 in `out`, `hi`, `lo` and `z` asks for the exact clock of the deadline, not the clock of the instruction. Then `q`, `c` and `x`
do not count: a timed action moves one pin, and `out` shifts one bit.

- If `D < 0` it becomes the pending action. It is performed in the clock in which `TIME[15:0]` equals the deadline.
- If `D = 0` it is performed in this clock.
- If `D > 0` it is performed in this clock and the error flag `late` is set.
- If the deadline is stale, the same as `D > 0`, whatever `D` is. A `waitt` that finds it stale leaves it stale: a program that was late for so long has to
  start again with `sync` or `at`.
- If there was already a pending action that is not performed in this very clock, the new one replaces it and the error flag
  `lost` is set. `sync` and `at` do the same: they drop such an action and set `lost`. No other instruction touches a pending action.

The deadline that counts is the one before the instruction of this clock changes it. A pending action has its deadline 1 to 32,768 clocks away.
**It is performed in that exact clock**, unless it is replaced (`lost`), the host halts the thread, or another action of its own group wins the same
pin in the same clock (section 11).

## 5. Addresses

| s | Address of `ld` and `st` | Written as |
|---|---|---|
| 0 to 5 | register s + imm6 | `[r4+3]` |
| 6 | Page of the thread: `t × 0x100` + imm6 | `[3]` |
| 7, imm6 = `00 rrrr` | Register rrrr of the line unit of the thread | `LU.RXD` |
| 7, imm6 = `01 rrrr` | Register rrrr of the other line unit | `LUX.RXD` |
| 7, imm6 = `10 rrrr` | System register rrrr | `SYS.PINS` |
| 7, imm6 = `11 rrrr` | Word rrrr of the page of the partner, thread `t XOR 1` | `PAIR.3` |

The sum is cut to 12 bits. Map of a cluster:

| Address | Content | Threads | Host |
|---|---|---|---|
| `0x000`–`0x3FF` | Data memory | Read all, write the blocks of their group | Read, write |
| `0x400`–`0x4FF` | Line unit 0 | Read all, write if it is of their group | Read, write |
| `0x500`–`0x5FF` | Line unit 1 | The same | Read, write |
| `0x600`–`0x6FF` | System registers | Read, write only `PORT` and `PORTZ` | Read, write except those two |
| `0x800`–`0xBFF` | Program memory | Reads 0 | Read, write |

Everything that the tables of this text do not mark as readable reads 0. A write to something that they do not mark as writable is ignored,
and if it comes from a thread it sets the error flag `deny`.

**Who uses the bus.** In each clock the bus belongs to the executing thread if its instruction is `ld` or `st`. Otherwise a request
of the host is served. Every access takes one clock, and nobody can make a thread wait. The program memory has a port of its own: the host
uses it in the clocks in which the thread that would fetch, `(TIME + 2) mod 4`, is halted, whatever happens on the bus.

## 6. Groups

**A protocol is a group:** some threads, some pins, some memory and perhaps a line unit. What a program does cannot reach
outside its group. A cluster has four groups. After reset everything is in group 0, so a simple use needs no configuration.

| Group g may | If |
|---|---|
| Write a block of 128 words of data memory | the block is of group g (`MEMGRP`) |
| Write a line unit, wait for its flags and clear them | the line unit is of group g (`GROUP`) |
| Move an output pin | the pin is of its cluster and of group g (pin matrix) |
| Reach a pin with a line of a line unit | the unit is of the cluster and of the group of the pin, else the line is 0 there |
| Raise the mailbox flags of another thread | that thread is of group g, or its mailbox is open (`GROUP`) |

What a thread tries beyond this has no effect and sets its error flag `deny`, in the clock in which it would have happened. Of an action
on several pins, those that the thread may move do move. Reading is always allowed.

**Property to prove.** Take two executions with the same inputs that differ only in the registers, memory blocks and line units of the other
groups, and in words of program memory that group g does not fetch. In every clock the threads, line units, memory blocks and pins of group g are the same in both, as long as

- group g reads nothing of the others: neither their memory and line units, nor lines of their units, nor system registers other than `TIMEL`,
  `TIMEH` and `PINS`;
- nobody outside raises its mailbox flags, which is certain while its mailboxes are closed;
- `GROUP`, `MEMGRP` and the words `PINn` of the pins of group g are the same in both and do not change;
- the host does nothing, or only loads, starts and stops the other groups.

[`verif/isolation/`](../verif/isolation) proves it on the RTL.

## 7. System registers

Offsets from `0x600`. W1C means that writing a 1 clears the bit. If a bit is raised and cleared in the same clock, it stays raised.

| Offset | Name | Host | Content |
|---|---|---|---|
| 0 | `RUN` | RW | 3:0 one bit per thread |
| 1 | `GROUP` | W | 1:0, 3:2, 5:4, 7:6 group of threads 0 to 3. 9:8, 11:10 group of line units 0, 1. 12 + t: the mailbox of thread t is open to any group |
| 2 | `MEMGRP` | W | Two bits per block of 128 words of data memory, block 0 in 1:0 |
| 3 | `IRQEN` | W | 7:0 host events that interrupt. 8 any error of the cluster or of the host port |
| 4 | `FLAGS` | R, W1C | 7:0 mailbox flags. 11:8 flags of line unit 0. 15:12 of line unit 1 |
| 5 | `MAIL` | W | 7:0 raises mailbox flags |
| 6 | `HEV` | R, W1C | 7:0 host events |
| 7 | `ERR` | R, W1C | Four bits per thread, thread 0 in 3:0: 0 `late`, 1 `lost`, 2 `deny`, 3 `illegal` |
| 8 | `ERR2` | R, W1C | 0, 1: line unit 0, 1 received a word before `RXD` was read, and the old word is lost. 2, 3: line unit 0, 1 was given a word while its buffer was full or it was off, and one word is lost. 4, 5: line unit 0, 1 had no next word after one with `MORE` |
| 9 | `TIMEL` | R | `TIME[15:0]` |
| A | `TIMEH` | R | `TIME[31:16]` |
| B | `PINS` | R | 12:0 input pins, as the programs see them |
| C | `PORT` | | Threads only. For each i with bit 8 + i set, `uio[i]` takes the level of bit i, driven |
| D | `PORTZ` | | Threads only. For each i with bit 8 + i set, releases `uio[i]` (level 1, enable 0) |
| 10 to 13 | `PC0` to `PC3` | R | 9:0 `pc` of threads 0 to 3, to see where a program waits |

Registers of the whole chip, at the host address of cluster 7:

| Offset | Name | Host | Content |
|---|---|---|---|
| `0x000` | `ID` | R | `0x5112`: the low byte is the version of this text |
| `0x001` | `SIZE` | R | 3:0 `N_CLUSTER`. 11:4 `N_LUT` |
| `0x002` | `SUM` | RW | A write sets it. Every other data word of a write is added to it when it is served, whatever its address. Checks a load, because the configuration cannot be read back |
| `0x003` | `HERR` | R, W1C | 0: a word of the host was lost, or the data of a read came too late (section 12) |
| `0x010`–`0x01D` | `PIN0`–`PIN13` | W | Pin matrix, one word per output (section 11) |

## 8. Flags, events and errors

A flag stays raised until its only consumer clears it. It does not count: two events before the consumer looks are one.

- **Mailbox:** two flags per thread, `2t` and `2t + 1`. Raised by `signal`, by `signalx` of the other cluster (only if the mailbox is
  open, else `deny`, as always in a chip with one cluster) or by the host. In the mask of `signal` and `signalx`, bits `2k + 1 : 2k` are for
  thread `t XOR k`: bits 1:0 the thread itself, 3:2 its partner. The permission is looked at for each thread of the mask.
- **Line unit:** four flags each. 0 `TXE`, the transmit buffer became free. 1 `RXF`, a word was received. 2 and 3 `EV0` and `EV1`, an
  output of the eFPGA went from 0 to 1.
- **Host events:** two per thread, raised by `notify`, cleared by the host.

`waite mask` looks at eight flags. With `h` = 0: bits 1:0 the mailbox of the thread, the rest read 0. With `h` = 1: bits 3:0 the flags of its line
unit and bits 7:4 those of the other one. It finishes if any flag of the mask is raised, if `o` = 1 (`teste`, does not wait), or if `w` = 1 and
the deadline is due. Then it clears the flags that it found and, if `g` = 1, writes them to the low byte of `r7`, with the high byte at 0 (all 0 if it found none). A flag that is
raised in the clock in which it is cleared stays raised. A flag of a line unit of another group, if the mask asks for it, reads 0 and sets
`deny` in every clock in which the instruction executes. If two threads wait for the same flag, the first one takes it. A read of `RXD` by the host or
by a thread of the group of the unit also clears `RXF`.

The interrupt pin is high while `(HEV AND IRQEN[7:0])` is not 0, or while `IRQEN[8]` is 1 and `ERR`, `ERR2` or `HERR` is not 0. It comes
from a flip-flop, so it follows one clock later.

## 9. Line unit

It turns words into bits and bits into words. The bits pass through the eFPGA, which decides what they look like on the wire
and when they are valid. **A word of n bits, 1 to 16, is always in the low n bits of the register**, whatever the order in which its bits travel.
Offsets from the base of the unit:

| Offset | Name | Access | Content |
|---|---|---|---|
| 0 | `TXD` | W | Next word to send. Takes the current `TXC` with it |
| 1 | `TXC` | W | 3:0 bits of the word minus one. 7:4 `tag`, four bits for the eFPGA. 8 send the CRC instead of the data. 9 which half of the CRC. 10 `MORE`: another word has to follow without a gap |
| 2 | `RXD` | R | Last word received. The bits above the word are 0 |
| 3 | `RXS` | R | Receive shift register as it is now. It goes on moving with each new bit, also after `RXF` |
| 4 | `STAT` | R | 0 sending. 1 buffer full. 2 looking for the start pattern. 3 the word in `RXD` has not been read. 5:4 the outputs `ev` now. 11:8 bits received of the next word. 15:12 bits of the word in `RXD` minus one |
| 5 | `CTRL` | W | 0 `TXEN`. 1 `RXEN`. 2 `MSB` first. 3 `HUNT`. 4 `CRCSYNC`. 5 `CRCINV`. 6 `ALIGN`. 7 `FABEN`. 11:8 `RXNB`, bits per received word minus one. 12 `TXSYNC` |
| 6 | `DIV` | W | 11:0 clocks per bit. A write that is taken also starts both bit timers from 0 |
| 6 | `CAP` | R | `TIME[15:0]` of the last clock in which `EV0` was raised |
| 7 | `SYNC` | W | 7:0 start pattern. Bit 0 travels first, or bit 7 with `MSB` |
| 8 | `PSEL` | W | Input of the eFPGA pins 0 to 3, four bits each: 0 to 12 the input pins, 13 and 14 the lines 2 and 3 of the other line unit one clock later, 15 constant 0 |
| 9 | `CRCL` | R, W | CRC register 15:0. Writing anything loads the seed |
| A | `CRCH` | R | CRC register 31:16 |
| B, C | `POLYL`, `POLYH` | W | Polynomial, aligned to bit 31 |
| D, E | `SEEDL`, `SEEDH` | W | Seed, aligned to bit 31 |
| F | `MID` | W | 11:0 clocks from the start of a bit to its middle, or to the point where it has to be sampled |
| `0x40` + i | `CFG` | W | Configuration words of the eFPGA. They count from four clocks after the write. If `FABEN` is 1, its outputs are not defined in between. Up to `0xFF`, a word that does not exist is ignored without an error |

**Signals of the eFPGA.** While `FABEN` is 0 its flip-flops are held at 0 and all its outputs are 0. So write `CFG` first, and then `FABEN`.

| Input | Meaning | | Output | Meaning |
|---|---|---|---|---|
| `pin[3:0]` | The four inputs chosen by `PSEL` | | `line[3:0]` | To the pin matrix |
| `tx_bit` | Bit being sent | | `rx_bit`, `rx_valid` | A received bit, and that it counts |
| `tx_end` | Last clock of the bit | | `tx_stall` | At `tx_end`: repeat the bit instead of taking the next |
| `tx_half` | First part of the bit, until `MID` | | `restart` | Restart the receive bit timer |
| `tx_act` | A word is being sent | | `rx_cut` | The received word ends here |
| `rx_mid`, `rx_end` | Middle and end of the receive bit timer | | `ev[1:0]` | Flags `EV0`, `EV1` |
| `rx_last` | The next bit completes the word | | `crc_bit`, `crc_valid` | A bit for the CRC, and that it counts |
| `rx_hunt` | Looking for the start pattern | | | |
| `crc_msb` | Bit 31 of the CRC register | | | |
| `tag[3:0]` | From `TXC` | | | |

**Behaviour in each clock.** Everything is 0 after reset.

| State | Meaning |
|---|---|
| `tbuf tctl tfull` | Transmit buffer, the `TXC` that came with it, and that it is full |
| `tact tsh tpos tcnt tmore tag tc` | Sending, word being sent, position of its bit, bits left, its `MORE`, tag, clocks since the start of the bit |
| `rc` | Clocks since the start of the received bit |
| `ron hunt rsh rcnt rnb` | `RXEN` one clock later, looking for the pattern, bits received, how many, bits of this word minus one |
| `rxd rlen rfull` | Last word, its bits minus one, and that nobody has read it |
| `crc` | CRC register |

```
rx_end  = (rc == DIV - 1)                                  rx_mid  = (rc == MID)
tx_end  = tact and (TXSYNC ? rx_end : tc == DIV - 1)       tx_half = (TXSYNC ? rc : tc) < MID
tx_bit  = tsh[tpos]                                        size    = (rcnt == 0) ? RXNB : rnb
tx_act  = tact        rx_hunt = hunt                       rx_last = not hunt and (rcnt == size)
flush   = restart and ALIGN
load    = TXEN and tfull and not flush and (tact ? tx_end and not tx_stall and tcnt == 0 : not TXSYNC or rx_end)

Transmit
  if not TXEN or flush:      tact = 0, tfull = 0, tc = 0,  raise TXE if tfull was 1
  else if load:              tsh = tctl.crc ? crc_half(tctl.half) : tbuf,  tcnt = tctl.bits,  tag = tctl.tag,
                             tpos = not MSB ? 0 : tctl.crc ? 15 : tctl.bits,  tmore = tctl.more,
                             tc = 0,  tact = 1,  tfull = 0,  raise TXE
  else if tact:              tc = tx_end ? 0 : tc + 1
                             if tx_end and not tx_stall:  if tcnt == 0: tact = 0,  raise ERR2[4 + u] if tmore
                                                          else: tcnt = tcnt - 1,  tpos = MSB ? tpos - 1 : tpos + 1
  if a write to DIV is taken:  tc = 0
  if not tact and not load:  tag = TXC.tag
  then, a write to TXD:      if TXEN:  tbuf = word, tctl = TXC, tfull = 1
                             if not TXEN, or tfull and not load and not flush:  raise ERR2[2 + u]

Receive
  rc = (restart or rx_end or a write to DIV is taken) ? 0 : rc + 1,  ron = RXEN
  new  = not rx_valid ? rsh : (MSB or hunt) ? {rsh[14:0], rx_bit} : rsh with rx_bit in position rcnt
  n    = rcnt + rx_valid                                   bits of this word, with the one of this clock
  done = ron and not flush and not hunt and ((rx_valid and rcnt == size) or (rx_cut and n > 0))
  if not ron or flush:       hunt = HUNT,  rcnt = 0
  else if hunt:              rsh = new
                             if rx_valid:  if rcnt < 7: rcnt = rcnt + 1
                                           else if the last 8 bits, with the new one, are SYNC: hunt = 0, rcnt = 0
  else:                      rsh = new,  rnb = size
                             if done:  rxd = low n bits of new, the rest 0,  rlen = n - 1,  rcnt = 0,  raise RXF
                             else:     rcnt = n
  rfull: 1 after done, else 0 after a read of RXD by the host or by a thread of the group of the unit
                             if done and rfull, and there is no such read in this clock:  raise ERR2[u]

Flags
  raise EV0, and CAP = TIME[15:0], if ev[0] is 1 and was 0 one clock before.  EV1 the same with ev[1], without CAP

CRC
  if CRCL is written or (CRCSYNC and hunt and not tact):  crc = SEED
  else if crc_valid:         crc = (crc << 1) XOR (crc[31] XOR crc_bit ? POLY : 0)
  crc_half(h) = (MSB ? (h ? v[15:0] : v[31:16]) : (h ? w[31:16] : w[15:0])) XOR (CRCINV ? all ones : 0)
                v is the new value of crc, with the bit of this clock.  w is v with its 32 bits in the opposite order
```

Every value on the right is the one of clock c, and every value on the left is the one of clock c + 1, except `v`. The counters `rc` and `tc` have 12 bits
and `DIV - 1` wraps, so `DIV` = 0 is 4096 clocks.

- **Configuration registers.** `DIV`, `MID`, `SYNC`, `PSEL`, `POLY`, `SEED` and `CFG` of a line unit take one word every two clocks. A write to one of them in
  the clock right after one that was taken is lost and raises `ERR2[2 + u]`. One thread alone never writes that fast. `SUM` and `HERR` say nothing of this
  loss: a host that configures a unit while a thread writes to it has to look at `ERR2` too.
- **`TXE`** says that the buffer became free, not that it is free now. If somebody may have filled it again, look at `STAT[1]` before you write.
- **`DIV` starts the bit timers.** In the clock in which `DIV` has its new value, `rc` and `tc` are 0. In the clock of the write everything else goes on with
  the old `DIV`. So a bit that is being sent or received starts its time again, and no timer is left above the new `DIV`, counting to 4096. A write that is
  lost does not touch the timers.
- **Size of a received word.** It is the `RXNB` that `CTRL` had at the first bit of the word. After `RXF` a thread has the time of one bit to change it.
- **`rx_cut`** ends a word early: with the bit of this clock if `rx_valid`, without it if not. Without any bit it does nothing. The short word can come one bit after the
  full one before it. A thread that needs longer than that to read `RXD` loses one of them, and only `ERR2[u]` tells.
- **`TXSYNC`** makes the transmitter follow the receive bit timer, for a bus where everybody shares the bit time, such as CAN, and for a bit that is not a whole number of clocks ([how](../sw/fabric/README.md)). Change it only while nothing is
  sent: the other timer may have passed the end of the bit, and that bit would last up to 4096 clocks more.
- **`ALIGN`** is for protocols with an external clock. `restart` then ends a transfer: both directions drop what they have and begin again with a whole
  word. This is not an error. The first word of the next transfer has to be written after that.
- **A CRC of n bits** has its polynomial and its seed in the high n bits. `crc_valid` must be 0 while a CRC word is sent. Its first half is always `h` = 0.

| CRC | `POLY` | `SEED` | `MSB` | `CRCINV` | Register after a good frame with its CRC |
|---|---|---|---|---|---|
| Ethernet, 32 bits | `0x04C11DB7` | `0xFFFFFFFF` | 0 | 1 | `0xC704DD7B` |
| USB data, 16 bits | `0x80050000` | `0xFFFF0000` | 0 | 1 | `0x800D0000` |
| USB token, 5 bits | `0x28000000` | `0xF8000000` | 0 | 1 | `0x60000000` |
| CAN, 15 bits | `0x8B320000` | 0 | 1 | 0 | 0 |

## 10. eFPGA

`N_LUT` = 16 **elements**, each with a table of four inputs (LUT) and a flip-flop, and one 4-bit counter. Elements 0 to 7 are the **first level**,
8 to 15 the second. Only the second level, the controls and the outputs can see a LUT without its flip-flop, and the second level only those of the first. So no signal
crosses more than two LUTs, and no configuration can make a loop. A configuration of zeros gives zeros. It is programmed in Verilog and compiled to 39 `CFG` words.
The reasons and the data are in `prototype/fabric_study/`.

**Sources**

| Number | Signal |
|---|---|
| 0 to 16 | The inputs of section 9, in this order: `pin[3:0] tx_bit tx_end tx_half tx_act rx_mid rx_end crc_msb rx_hunt rx_last tag[3:0]`, bit 0 of each first |
| 17, 18 | `pin_q[1:0]`: `pin[1:0]` one clock later. Made here. These two flip-flops also run while `FABEN` is 0 |
| 19 + e | Element e, 0 to 15 |
| 35 to 38, 39 | Counter: bits `q[0]` to `q[3]`, and `tc` |

`y[e]` is the LUT of element e if `COMB[e]` = 1, else its flip-flop. As a source, element e is `y[e]` if e is of the first level and who looks is of the
second level or a control. In any other case it is the flip-flop.

**Inputs of an element.** Input i (0 to 3) of element e has a selector v of four bits. With d = e div 4, and lists that keep the order of the text:

| v | Source |
|---|---|
| 2h and 2h + 1, for h = 0 to 3 | The entries of group h at positions (i - h·d) mod 4 and (i - h·d - 1) mod 4, the lower position first |
| 8 to 13 | The six entries of T at the positions t with (t + e) mod 4 = i |
| 14, 15 | With A = the six entries of T where (t + e) mod 4 = (i + 2) mod 4: A[2d mod 6] and A[(2d + 1) mod 6] |

Groups: 0 = {0, 1, 17, 18}, 1 = {4, 5, 6, 7}, 2 = {8, 9, 13, 14}, 3 = {2, 3, 15, 16}.
T = {counter `q[0]` to `q[3]`, `tc`, `crc_msb`, `rx_hunt`, `rx_last`, elements 0 to 15}.

**Flip-flop.** While `FABEN` is 0 it becomes 0. Else, if `CE[e]` = 0 or the control `ce` is 1, it takes the LUT. The table is read at the address {input 3, 2, 1, 0}.

**Outputs.** In this order: `line[3:0] rx_bit rx_valid tx_stall restart ev[1:0] crc_bit crc_valid rx_cut`, bit 0 of each first, are outputs 0 to 12. Selector 0 is the constant 0.
Selectors 1 to 7 of output j are `y` of the elements (j + a) mod 16, with a in {0, 1, 3, 5, 9, 10, 12}, from the lowest element number to the highest. `rx_bit` also has 8 = `pin_q[0]` and 9 = `pin_q[1]`,
and gives 0 from 10 to 15. The four lines have an inversion bit after the selector. All outputs are 0 while `FABEN` is 0.

**Controls.** Each has a selector of four bits and an inversion bit. 0 is the constant 0. For `count` and `ce`, 1 to 4 are `tx_end tx_act rx_mid rx_end`. For
`clear`, `pin[0] tx_bit tx_act pin_q[0]`. For the three, 5 to 15 are elements 0 to 10.

**Counter.** `tc` = (q == `LIMIT`). In each clock, the first that applies:

1. `FABEN` = 0, or `clear` and (`count` or not `CLRCNT`): q = 0.
2. `count` and not `tc`: q = q + 1.
3. `count` and `tc`: q = 0, or it stays if `SAT`.

| `CFG` word | Content |
|---|---|
| 2e | Truth table of element e |
| 2e + 1 | Selectors of its inputs 0 to 3, input 0 in 3:0 |
| 32, 33 | `COMB`, `CE`, bit e for element e |
| 34 to 36 | Outputs 0 to 11, four bits each, output 0 in 3:0 of word 34. The selector of `rx_bit` has the four bits, the others the lower three. The upper bit is the inversion in the lines, and does not exist in the rest |
| 37 | 2:0 output 12. 7:4 `LIMIT`. 8 `SAT`. 9 `CLRCNT` |
| 38 | 4:0 `count`. 9:5 `clear`. 14:10 `ce`. The inversion is the upper bit of the five |

Bits that are not described do not exist: 609 of the 624 do.

## 11. Pin matrix

Numbers of the pins in the instructions, different for reading and for driving:

| Number | Read | Drive |
|---|---|---|
| 0 to 7 | `uio[0]` to `uio[7]` | `uio[0]` to `uio[7]` |
| 8 to 12 | `ui_in[3]` to `ui_in[7]` | `uo_out[0]`, `[1]`, `[4]`, `[5]`, `[6]` |
| 13 | Line 3 of the line unit of the thread, as it was one clock before | `uo_out[7]` |
| 14 | Line 3 of the other line unit, as it was one clock before | Does not exist: `deny` |
| 15 | 0 | Does not exist: `deny` |

Each output has a configuration word `PINn`, with n the number to drive it:

| Bits | Field | Meaning |
|---|---|---|
| 1:0 | group | Group whose threads may move the pin |
| 2 | cluster | Cluster of that group, and of the lines |
| 3 | source | 0 the threads, 1 a line |
| 6:4 | line | 6 line unit, 5:4 line |
| 8:7 | enable | 0 decided by the threads. 1 always driven. 2 driven while the neighbour line (`line XOR 1`) is 1. 3 open drain: driven only when low, and only ever to 0 |
| 9 | invert | Inverts the level of the line or of the action |
| 10, 11 | level, enable | Not stored: level and enable of the pin at the end of the clock of the write. In mode 3 bit 11 does not count. An action on the pin in that clock is lost, without an error if it was allowed. The other fields count from the next clock |

In each clock an output can get several actions: the one of the executing thread (`out`, `in` with clock, `hi`, `lo`, `z`, `PORT`, `PORTZ`) and the
pending actions that fall in this clock, up to four per cluster. An action of a thread that may not move the pin does not count. **On each pin the instruction
of this clock wins, and then the pending action of the thread with the lowest number.** The others are lost without an error. All actions of one clock on
different pins are performed.

- Level of the pin at the end of the clock: `invert XOR` the line, if the source is a line. If not, `invert XOR` the level of the action. Without an
  action the pin keeps its level, whatever `invert` says.
- Enable: mode 0 takes the enable of the action or stays as it was, whatever the source. Mode 3 is the inverse of the new level.
- In mode 3 the wire `uio_out` of the pin is always 0 and only `uio_oe` moves. So an open-drain pin never drives a 1, not even for the time between two
  wires that change in the same clock.
- A line is 0 for a pin of another cluster or group than its line unit (section 6), and in a cluster that does not exist.
- After reset every level and every enable is 0. The enable of `uo_out` pins does nothing.

So an open-drain pin is released from the start if the host writes its word with bit 10 at 1. To make one from a pin that was used in another way, do it in two
writes, the first one released: a write that changes the mode and pulls low moves both wires at once.

Turn on the eFPGA before giving a pin to one of its lines. And take the pin away first when the eFPGA is turned off or its line unit goes to another group: the
line becomes 0, and an open-drain pin would hold the bus low. The [board tools](../sw/quartet/board.py) write in this order.

A line that has to be high before the host has written anything, such as the input of a CAN transceiver, belongs on a `uio` pin with a pull-up: `uo_out` is
low after reset.

## 12. Host port

SPI mode 0, most significant bit first, words of 16 bits: `ui_in[0]` select (active low), `ui_in[1]` clock, `ui_in[2]` data in, `uo_out[3]` data out,
`uo_out[2]` interrupt.

- The first word after the select is `{write, cluster[2:0], address[11:0]}`. Then come data words, and the address adds one after each, inside
  its 12 bits, also after one that was dropped.
- A write is requested when the last bit of its word arrives. A read returns one word without meaning after the command, and then the data. Each word is
  requested when the previous one starts, so it has the time of a whole word to arrive. A read therefore also reads the word after the last one. If that one is `RXD`, it clears `RXF`:
  do not end a read of several registers in the one before `RXD`.
- Requests are served one at a time and in order, each in the first clock in which its target is free: the program memory, or the bus of the cluster. A write to
  a system register and any access to the registers of the chip need neither of them, and are served at once. After a served request the next one starts at the
  earliest three clocks later, because the address and the data of the first have to stay still.
- If a request is still waiting when the next word of the same transfer arrives, the new one is dropped and `HERR[0]` is set. A new command word cancels a
  request that still waits, and sets `HERR[0]` if it was a write. A request served in the clock in which the command ends is not cancelled. **So the host can always stop a thread**, even if the threads leave no free clock.
- If the data of a read does not arrive in time, the last word that was read goes out again and `HERR[0]` is set.
- An address of a cluster that does not exist answers at once: it reads 0 and ignores writes.
- Mode 0, with one difference: the data out changes after the **rising** edge of the clock, and the controller samples it at the next one. It changes two to three clocks
  of the chip later, plus the delay of the chip and of the pads. At 60 MHz that is up to about 75 ns at the pins of the package
  ([computed](layout.md#outside-the-tile), not measured), so at 10 MHz 25 ns are left for the board and the set-up of the controller.
- The chip always drives the data out. It is 0 while the select is high, and never released: no other device can share that wire.
- The clock must be low and high at least 3 clocks of the chip each: 10 MHz with a chip at 60 MHz. The select must be high at least 3 clocks between two
  transfers, and it must not change in the 3 clocks before the first rising edge of the clock nor in the 3 after the last one.
- Raising the select in the middle of a word drops that word. A request that was complete goes on. In a read, the first clock edge of a word already asks for the next
  one, so also a word that is cut can clear `RXF`.

## 13. Reset

`rst_n` acts at once and is released in step with the clock. It has to be low for at least four clocks, because the flip-flops of the inputs have no reset
and need two clocks to take the level of the pins. All registers, flags and configuration are 0 after it, except `pc`.
No thread and no pin moves until the host writes something.

**A reset keeps nothing of the program and data memories**, planned or not. They have no reset, and the one of the flip-flops can move an address or an enable
in the middle of an access, so any word can change. The host loads again all that is read or executed.

**The pins are only released after a reset.** Before the first one since the chip has power, a `uio` pin can drive any level. In Tiny Tapeout a project gets its power when it is
selected: the reset has to be low from before that until the clock runs. Nothing outside may drive a pin of the chip, or act on one, until the host has read the ID.

## 14. Assembly language

```
.equ  BAUD_DIV, 520          ; constant
.pin  TX, uo4                ; names of pins: uio0..uio7, ui3..ui7 to read, uo0 uo1 uo4..uo7 to drive
.data 0, BAUD_DIV            ; initial content of word 0 of the page of the thread
start:
   ld    r0, [0]
   sync  r0
   lo    TX, t               ; options after the operands: t, msb, x4, to, get, clk=PIN, pair=PIN
   waitt r0
```

One instruction per line, comments after `;`, labels end in `:`. Numbers are decimal, `0x` or `0b`, and expressions use `+ - * / << >> & |` and
parentheses. Flags by name: `MAIL0 MAIL1`, `LU.TXE LU.RXF LU.EV0 LU.EV1`, `LUX.` for the other unit, and for `signal` `SELF0 SELF1 PAIR0 PAIR1 FAR0 FAR1 FARPAIR0 FARPAIR1`,
where `FAR` is thread `t XOR 2` and `FARPAIR` thread `t XOR 3`. The assembler chooses `h` from the names and rejects a mixture. Pins 13 to 15 are read as `LU.LINE3`, `LUX.LINE3` and `ZERO`.

Short forms: `li d, value` is `ldi`, followed by `ldih` if the value does not fit in 8 bits. `call label` is `jal r5, label` and `ret` is `jr r5`. `.word value` puts any
word in the program. A value that does not fit, an unknown name, an option that the instruction does not have, or `t` together with `x4`, `clk=` or `pair=`, is an error with file
and line. Definitions from outside (`-D`, `--pin`) replace those of the source.

## 15. Open points and changes

| Point | Who closes it |
|---|---|
| `N_CLUSTER`: 1 or 2 | Layout trials |
| Configuration bits: flip-flop, latch with registered gate, or own cell | Layout trials and study in `phys/cells/` |

| Version | Change |
|---|---|
| 0.1 | First draft |
| 1.0 | After three independent reviews and the first assembler. **Threads:** `stale`, `ror4`, `cmp` without sign, all four `v e` legal, zero extension written down. **Bus:** writes to system registers do not need it, program memory has its own port. **Groups:** a line only reaches pins of its group. **Registers:** the host clears `FLAGS`, `PC0`–`PC3`. **Line unit:** words always in the low bits, `MID`, `TXSYNC`, `MORE`, `CAP`, `rx_cut`, `rx_last`, size of a word taken at its first bit, eight new bits before a start pattern, CRC with the last bit, exact error flags, eFPGA outputs at 0 while it is off. **Pins:** level and enable in the write of `PINn`. **Host:** a new command cancels what waits, timing of clock and select. **Reset:** inputs without reset |
| 1.1 | **Line unit:** a write to `DIV` starts both bit timers from 0. Before, a timer above the new `DIV` counted to 4096 once, and the unit was deaf for up to 68 µs |
| 1.2 | **Pins:** an open-drain pin sends 0 to its pad and only moves the enable. Before, level and enable moved together, and the pad could drive a 1 for about 0.1 ns. In its `PINn` bit 11 does not count |
