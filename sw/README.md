# Programming the quartet chip

The chip has four threads per cluster. Each thread runs one instruction every 4 clocks, always in the same clocks,
whatever the others do. You write its program in assembly language, assemble it on your computer, and the host (the
microcontroller of the board, or anything with SPI) writes the words into the chip. The exact behaviour of the chip is in
[docs/spec.md](../docs/spec.md).

| Module | Job | Runs on |
|---|---|---|
| `quartet.asm` | Source to words | Computer |
| `quartet.disasm` | Words to source | Computer |
| `quartet.board` | A set-up to the writes of the host, checked and in a safe order | Computer or microcontroller |
| `quartet.link` | The SPI port | Computer or microcontroller |
| `quartet.isa` | Every encoding, address and name | Both |

Python 3.11 or later, standard library only. On a microcontroller with MicroPython copy `quartet/__init__.py`,
`isa.py`, `link.py` and `board.py`. The times below are for a chip clock of 60 MHz.

## 1. Assemble

From the folder `sw/`:

```sh
python -m quartet.asm blink.s                              # prints listing, data page, pins and names
python -m quartet.asm blink.s -o blink.hex                 # words, one per line, from the start of the page
python -m quartet.asm blink.s --json blink.json            # words, data, pins and names, to load later
python -m quartet.asm uart_tx.s -D BIT=6250 --pin TX=uio0  # 9600 bit/s on another pin
python -m quartet.asm uart_tx.s --data uart_tx.data.hex --list uart_tx.lst
python -m quartet.disasm blink.hex                         # back to source
```

`-D NAME=value` replaces the `.equ` of that name, and `--pin NAME=PIN` the `.pin`, so one source serves many set-ups.
An error names the file, the line, what is wrong and what is allowed:

```
blink.s:7: error: `addi` takes -128 to 127, not 200
```

In Python:

```python
from quartet.asm import assemble, assemble_file
result = assemble_file("blink.s", defines={"TICKS": 500}, pins={"LED": "uo5"})
# result.words, result.data, result.pins, result.names, result.listing, result.warnings
```

## 2. Load

The host needs one function that does one SPI transaction: select low, send and receive the same number of bytes,
select high. SPI mode 0, at most one fifth of the clock of the chip (12 MHz for 60 MHz). For the RP2350 of the demo
board, with MicroPython (check the pins against your board):

```python
from machine import Pin, SPI
cs = Pin(17, Pin.OUT, value=1)
spi = SPI(0, baudrate=8_000_000, polarity=0, phase=0, sck=Pin(18), mosi=Pin(19), miso=Pin(36))

def transfer(data):
    reply = bytearray(len(data))
    cs(0)
    spi.write_readinto(data, reply)
    cs(1)
    return reply
```

Then describe the set-up and apply it. This loads the two programs of example 3:

<!-- run -->
```python
from quartet.asm import assemble_file
from quartet.board import Board
from quartet.link import Link

link = Link(transfer)
board = Board()
board.thread(0, assemble_file("ping.s"))
board.thread(1, assemble_file("pong.s"))
board.plan().apply(link)
```

`apply` checks that a chip answers, stops the threads, writes programs, data, groups and pins, compares the register
`SUM` with what it has to be, and only then starts the threads. If the load fails it raises `BoardError` and they stay
stopped; apply the same plan again.

To change one protocol while the others run, copy the set-up, change the copy and give the old one. Only the threads
that change are stopped:

<!-- run -->
```python
new = board.copy()
new.drop_thread(2)
new.thread(2, assemble_file("blink.s", pins={"LED": "uo5"}))
new.plan(previous=board).apply(link)
board = new
```

On the microcontroller, where there is no assembler, give `thread()` the content of the `--json` file
(`board.thread(0, json.load(open("blink.json")))`) or a list of words and `data={0: 520}`.

### What a set-up can say

| Call | Sets |
|---|---|
| `Board(n_cluster=1)` | One or two clusters |
| `thread(t, program, data={}, group=0, cluster=0, start=True, open_mailbox=False, drives=())` | Program and parameters of a thread. `drives`: pins it moves through `SYS.PORT` |
| `line_unit(u, group=0, cluster=0, ctrl=0, txc=0, div=0, sync=0, psel=0, poly=0, seed=0, cfg=())` | Registers and eFPGA of a line unit |
| `memory(address, words=(), size=None, group=0, cluster=0)` | A region of data memory and the group that may write it |
| `pin(name, group=None, cluster=None, line=None, source=None, enable="thread", invert=False, shared=False)` | A word of the pin matrix |
| `interrupts(events=0, errors=False, cluster=0)` | Host events that raise the interrupt pin |
| `drop_thread`, `drop_line_unit`, `drop_memory`, `drop_pin` | Take something out of a copy |
| `check()` | All the checks, without writing. Returns the warnings |
| `plan(previous=None, restart=())` | The writes. `plan.writes()` lists them, `plan.sum()` is the final `SUM` |

A pin that a program drives goes to the group of its thread without a `pin()` call. A block of 128 words of data memory
in the page of a thread goes to the group of that thread. Before writing anything the board rejects: two programs on
one pin, a pin of another group, a program without rights on its line unit, a signal to a closed mailbox, memory regions
that overlap, and programs that run into the page of another. It cannot check addresses that a program computes.

## 3. Instructions

`d` and `s` are registers: `r0` to `r7`; `osr` is `r6` and `isr` is `r7`. A **deadline** is a 16-bit time of the thread,
and it is **due** when the time has reached it (as a signed difference, so it reaches 32767 clocks ahead).

| Instruction | What it does |
|---|---|
| `nop` | Nothing |
| `signal mask` | Raises mailbox flags of threads of this cluster: `SELF0 SELF1 PAIR0 PAIR1 T2_0 T2_1 T3_0 T3_1` |
| `signalx mask` | The same in the other cluster |
| `notify mask` | Raises the host events of this thread (mask 0 to 3) |
| `ldi d, imm` | d = imm (0 to 255) |
| `ldih d, imm` | High byte of d = imm, the low byte stays |
| `addi d, imm` | d = d + imm (-128 to 127) |
| `andi d, imm` | d = d AND imm (0 to 255) |
| `add d, s` | d = d + s |
| `sub d, s` | d = d - s |
| `and d, s` | d = d AND s |
| `or d, s` | d = d OR s |
| `xor d, s` | d = d XOR s |
| `not d, s` | d = NOT s |
| `shl d, s` | d = s shifted left one bit |
| `shr d, s` | d = s shifted right one bit |
| `mov d, s` | d = s |
| `swap d, s` | d = s with its bytes exchanged |
| `par d, s` | d = 1 if s has an odd number of ones, else 0 |
| `now d` | d = low half of the time |
| `nowh d` | d = high half of the time, coherent right after `now` |
| `cmp d, s` | Flags of d - s |
| `own d, s` | d = address of the page of this thread + low byte of s |
| `jmp label` | Jumps (-256 to 255 words away) |
| `bz label` | Jumps if z |
| `bnz label` | Jumps if not z |
| `bn label` | Jumps if n |
| `bnn label` | Jumps if not n |
| `bdue label` | Jumps if the deadline is due |
| `bndue label` | Jumps if the deadline is not due |
| `jr s` | Jumps to the address in s |
| `djnz d, label` | d = d - 1, jumps if it is not 0 |
| `jal d, label` | d = address of the next instruction, and jumps |
| `call label` | `jal r5, label` |
| `ret` | `jr r5` |
| `out p [, msb] [, t] [, x4] [, clk=PIN]` | Sends the next bit of `r6` to pin p; `clk` goes low |
| `in p [, msb] [, x4] [, clk=PIN]` | Shifts the level of pin p into `r7`; `clk` goes high |
| `hi p [, t] [, pair=PIN]` | Drives p high; `pair` gets the opposite level |
| `lo p [, t] [, pair=PIN]` | Drives p low |
| `z p [, t] [, pair=PIN]` | Releases p |
| `waitp p, v [, to]` | Waits until pin p has level v; `to`: gives up when due |
| `tstp p, v` | Looks at pin p without waiting; z is set if it does not have level v |
| `waitt d` | Waits until due, then deadline = deadline + d |
| `sync d` | deadline = now + d |
| `at d` | deadline = d |
| `ld d, address` | d = memory or register |
| `st d, address` | memory or register = d |
| `cmpi d, imm` | Flags of d - imm (0 to 255) |
| `tsti d, imm` | Flags of d AND imm (0 to 255) |
| `waite mask [, to] [, get]` | Waits for one of these flags and clears it; `to`: gives up when due; `get`: the flags found go to `r7` |
| `teste mask [, get]` | The same without waiting |

**Flags z and n** are changed only by `add sub and or xor not shl shr par cmp addi andi cmpi tsti`, and by
`waitp tstp waite teste`, which set z if the condition was **not** met and clear n. So after `waitp RX, 0, to`,
`bz` jumps if it gave up and the pin never went low.

**Options:** `msb` moves the highest bit first. `x4` moves four bits on the four pins of the group of p (0–3, 4–7,
8–11 or 12–15). `t` performs the action at the exact clock of the deadline; a timed action moves one pin, so it takes
no `x4`, `clk` or `pair`, and a thread holds one at a time.

**Pins:** to drive `uio0`–`uio7`, `uo0 uo1 uo4 uo5 uo6 uo7`; to read `uio0`–`uio7`, `ui3`–`ui7`, `LU.LINE3`,
`LUX.LINE3` (line 3 of the line units) and `ZERO`. `ui0`–`ui2`, `uo2` and `uo3` are the host port.

**Addresses** of `ld` and `st`:

| Written | Address |
|---|---|
| `[r0]` to `[r5+63]` | Register `r0`–`r5` plus 0 to 63 |
| `[5]` | Word 0 to 63 of the data page of this thread |
| `LU.name`, `LUX.name` | This line unit, the other one: `TXD TXC RXD RXS STAT CTRL DIV SYNC PSEL CRCL CRCH POLYL POLYH SEEDL SEEDH` |
| `SYS.name` | `RUN GROUP MEMGRP IRQEN FLAGS MAIL HEV ERR ERR2 TIMEL TIMEH PINS PORT PORTZ` |
| `PAIR.n` | Word 0 to 15 of the data page of the partner thread |

**Flags of `waite` and `teste`:** `MAIL0 MAIL1` (mailbox of this thread), or `LU.TXE LU.RXF LU.EV0 LU.EV1` and the same
with `LUX.`, joined with `|`. One instruction cannot mix the two kinds. `0` is no flag.

## 4. Language

One instruction per line. Comments start with `;`. A label is a name and `:`; its value is its address from the start of
the page. Numbers are decimal, `0x` or `0b`; expressions use `+ - * / << >> & |` and parentheses, and `/` drops the
remainder. Names are case sensitive.

| Directive | Meaning |
|---|---|
| `.equ NAME, value` | Constant |
| `.pin NAME, PIN` | Name of a pin |
| `.data index, value` | Initial value of word `index` (0 to 255) of the data page of the thread |
| `.word value` | Any 16-bit word in the program |

The assembler warns when a program is longer than a page of 256 words, when a label is never used (the label at address
0 is the entry and does not count), when the thread can run past the end of the program, when `x4` names pins that do not
exist and when a `st` has no effect.

## 5. Example: blink with exact times

<!-- file: blink.s -->
```asm
.pin   LED, uo0
.equ   TICK, 30000              ; 0.5 ms
.equ   TICKS, 1000              ; ticks in half a period: 0.5 s

        ldi   r0, TICK & 0xFF
        ldih  r0, TICK >> 8
        sync  r0
again:
        hi    LED, t
        ldi   r1, TICKS & 0xFF
        ldih  r1, TICKS >> 8
on:     waitt r0
        djnz  r1, on
        lo    LED, t
        ldi   r1, TICKS & 0xFF
        ldih  r1, TICKS >> 8
off:    waitt r0
        djnz  r1, off
        jmp   again
```

| Line | What happens |
|---|---|
| `.pin`, `.equ` | Names. `TICK` has to be under 32768, so half a second is counted in ticks |
| `ldi`, `ldih` | `r0 = 30000`. A 16-bit constant takes two instructions |
| `sync r0` | First deadline: 30000 clocks from now |
| `hi LED, t` | Does not move the pin yet: it rises in the clock of the deadline |
| `ldi r1`, `ldih r1` | 1000 ticks to count |
| `on: waitt r0` | Sleeps until the deadline, then moves it 30000 clocks on. Errors do not add up |
| `djnz r1, on` | 1000 times |
| `lo LED, t` | The pin falls at the next deadline: exactly 30,000,000 clocks after it rose |
| `off:` and `jmp again` | The same for the low half. Period 60,000,000 clocks, 1 Hz, without jitter |

The order matters: give a timed action first and then wait. It is performed in the very clock of the deadline, while
an action without `t` happens whenever the program gets there.

## 6. Example: UART transmitter

8 data bits, no parity, one stop bit. The host puts a byte in the data page, raises a mailbox flag and waits for an
event.

<!-- file: uart_tx.s -->
```asm
.pin   TX, uo4                  ; the USB-UART bridge of the board
.equ   BIT, 520                 ; clocks per bit: 115,385 bit/s
.data  0, BIT
.data  1, 0x48                  ; the byte to send

        hi    TX
        ld    r0, [0]
next:
        waite MAIL0
        ld    osr, [1]
        sync  r0
        lo    TX, t
        ldi   r1, 8
bit:    waitt r0
        out   TX, t
        djnz  r1, bit
        waitt r0
        hi    TX, t
        waitt r0
        waitt r0
        notify 1
        jmp   next
```

| Line | What happens |
|---|---|
| `.data 0, BIT` | The bit time is a word of memory: the host can change the speed without assembling |
| `hi TX` | The line rests high |
| `ld r0, [0]` | `r0` = clocks per bit |
| `waite MAIL0` | The thread sleeps until flag 0 of its mailbox is raised, and clears it |
| `ld osr, [1]` | The byte goes to the output shift register, `r6` |
| `sync r0` | The deadline is one bit time from now |
| `lo TX, t` | Start bit, at that deadline |
| `ldi r1, 8` | Eight data bits |
| `bit: waitt r0` | The bit before has just begun; the deadline moves to its end |
| `out TX, t` | The next bit of `osr`, lowest first, waits for the deadline |
| `djnz r1, bit` | Eight times |
| `waitt r0` | The last data bit begins |
| `hi TX, t` | The stop bit follows it |
| `waitt r0`, `waitt r0` | The stop bit begins, and ends |
| `notify 1` | Raises host event 0 of the thread: done |
| `jmp next` | Next byte |

The host side, with the program in thread 0:

<!-- run -->
```python
from quartet import isa

new = board.copy()
new.drop_thread(0)
new.drop_thread(1)
new.thread(0, assemble_file("uart_tx.s"))
new.plan(previous=board).apply(link)
board = new

link.write(0, isa.data_address(0, 1), ord("A"))       # the byte
link.write(0, isa.sys_address("MAIL"), 1 << 0)        # mailbox flag 0 of thread 0
while not link.read_word(0, isa.sys_address("HEV")) & 1:
    pass                                              # host event 0: sent
link.write(0, isa.sys_address("HEV"), 1)              # clear it
```

## 7. Example: two threads that signal each other

Thread 0 and thread 1 take turns. Each raises a flag of the other and sleeps until its own is raised.

<!-- file: ping.s -->
```asm
.pin   A, uo0

again:
        hi     A
        signal PAIR0
        waite  MAIL0
        lo     A
        signal PAIR0
        waite  MAIL0
        jmp    again
```

<!-- file: pong.s -->
```asm
.pin   B, uo1

again:
        waite  MAIL0
        hi     B
        signal PAIR0
        waite  MAIL0
        lo     B
        signal PAIR0
        jmp    again
```

| Line | What happens |
|---|---|
| `hi A` | Thread 0 goes first |
| `signal PAIR0` | Raises flag 0 of the mailbox of the partner, thread `t XOR 1`. It is visible from the next clock |
| `waite MAIL0` | Sleeps until the partner answers in flag 0 of this thread, and clears it |
| `lo A`, `signal`, `waite` | The second half of the turn |
| `waite MAIL0` in `pong.s` | Thread 1 starts by waiting. A flag raised before it gets there stays raised |
| `hi B`, `signal PAIR0` | It answers |

Both waves have a period of 44 clocks, high 20 and low 24, and `B` follows `A` by 9 clocks, every time.

A flag does not count: two signals before the partner looks are one. Here each side waits for the answer before it
signals again, so none is lost.

## 8. Things that surprise

- **A stopped thread keeps** its registers, flags and deadline, and its mailbox flags stay. The host cannot clear flags.
  Start a program by setting what it reads, and if an old mailbox flag would hurt, with `teste MAIL0 | MAIL1`.
- **Memory is unknown after reset.** Only the words of `.data` and of `memory()` are written.
- **The host cannot release a pin.** A pin that no program drives any more keeps its last level and enable. Release it
  in the program (`z`) before replacing it, or reset the chip.
- **A program may not run past its end:** the memory after it is unknown. End with `jmp` or `ret`.
- **Errors at run time** (`late`, `lost`, `deny`, `illegal`) are four bits per thread in `SYS.ERR`, thread 0 in the
  lowest; write ones to clear them. `late`: a timed action was asked after its deadline.
- The eFPGA is configured with the words of `cfg=`. Their format is not fixed yet, and this package has no compiler for
  them.
