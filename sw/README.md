# Programming the quartet chip

Four threads, one instruction per thread every four clocks. [Spec](../docs/spec.md). Python 3.11+.
[Compile Verilog](FABRIC.md) with
`line_unit(u,fabric="spi.v")`.

## Example: a UART transmitter

<!-- file: uart_tx.s -->
```asm
.pin   TX, uo4             ; to the USB bridge
.equ   BIT, 520            ; 115,385 bit/s at 60 MHz

        li     r0, BIT
        hi     TX          ; idle is high
next:   waite  MAIL0       ; wait for the host
        ld     osr, [1]    ; word 1 of my page
        sync   r0          ; deadline = now + one bit
        lo     TX, t       ; start bit, at the deadline
        li     r1, 8
bit:    waitt  r0          ; wait, then deadline += r0
        out    TX, t       ; next bit
        djnz   r1, bit
        waitt  r0
        hi     TX, t       ; stop bit
        waitt  r0
        waitt  r0          ; it ends
        notify 1           ; host event 0: sent
        jmp    next
```

```sh
cd sw
python -m quartet.asm uart_tx.s          # listing, errors, warnings
python -m quartet.asm uart_tx.s -D BIT=6250 --pin TX=uio0 -o tx.hex --json tx.json
python -m quartet.disasm tx.hex
```

Send a byte. Supply `transfer(data)`: select low, exchange bytes, select high, return reply. SPI mode 0, at most 1/6 of the chip clock.

<!-- run -->
```python
from quartet import isa
from quartet.asm import assemble_file
from quartet.board import Board
from quartet.link import Link

link = Link(transfer)
board = Board()
board.thread(0, assemble_file("uart_tx.s"))
board.pin("uo4", idle=1)                       # high before the program starts
board.plan().apply(link)                       # checks, loads, starts

link.write(0, isa.data_address(0, 1), ord("A"))
link.write(0, isa.sys_address("MAIL"), 1)
while not link.read_word(0, isa.sys_address("HEV")) & 1:
    pass
link.write(0, isa.sys_address("HEV"), 1)       # writing 1 clears
```

## Language

`;` comment, `name:` label. Numbers: `12 0x1F 0b101`, with `+ - * / << >> & |` and `()`. Directives:
`.equ NAME, value`, `.pin NAME, PIN`, `.data index, value`, `.word value`.

Registers `r0`-`r7`; `osr` is `r6`, `isr` `r7`. `d` destination, `s` source.

```
nop
ldi d,u8   ldih d,u8 (high byte)   li d,u16
addi d,-128..127   andi d,u8   tsti d,u8   cmpi d,u8
add|sub|and|or|xor d,s
not|shl|shr|mov|swap|par|ror4|cmp d,s
own d,s            address s & 0xFF of my page
now d    nowh d    time, low and high
jmp|bz|bnz|bn|bnn|bdue|bndue label
djnz d,label       jr s
jal d,label   call label   ret        (call and ret use r5)
ld d,address       st d,address
out p [,msb] [,t] [,x4] [,clk=PIN]    send the next bit of osr
in p [,msb] [,x4] [,clk=PIN]          shift a bit into isr
hi|lo|z p [,t] [,pair=PIN]            z releases
waitp p,v [,to]    tstp p,v
sync d   at d   waitt d
waite flags [,to] [,get]    teste flags [,get]
signal mask   signalx mask (other cluster)   notify mask (1, 2)
```

- `z`,`n`: set by arithmetic and logic. `cmp`: z equal, n d<s unsigned. After `waitp tstp waite teste`, z = it did
  **not** happen.
- Time: the deadline is 16 bits; *due* means reached. Use `sync` first. `sync d` takes d up to 32767. `t`: ask for
  the action, then `waitt`. One pin, one pending action. `to`: give up when due.
- `msb`: highest bit first. `x4`: four pins (0-3, 4-7, ...). `clk`: `out` lowers it, `in` raises it. `pair`: opposite
  level.
- Drive `uio0`-`uio7 uo0 uo1 uo4`-`uo7`. Read `uio0`-`uio7 ui3`-`ui7 LU.LINE3 LUX.LINE3 ZERO`.
- Addresses: `[r0]` to `[r5+63]`; `[0]`-`[63]` my data page; `PAIR.0`-`15` page of thread `t XOR 1`.
- `LU.` (my line unit), `LUX.` (the other): `TXD TXC RXD RXS STAT CTRL DIV CAP SYNC PSEL CRCL CRCH POLYL POLYH SEEDL
  SEEDH MID`.
- `SYS.`: `RUN FLAGS HEV ERR ERR2 TIMEL TIMEH PINS PORT PORTZ`. For the host: `GROUP MEMGRP IRQEN MAIL PC0`-`PC3`.
- `waite` flags, joined with `|`: `MAIL0 MAIL1`, or `LU.TXE LU.RXF LU.EV0 LU.EV1` and `LUX.` ones. No mixing. `get`: found flags go to `r7`.
- `signal`: `SELF0 SELF1 PAIR0 PAIR1 FAR0 FAR1 FARPAIR0 FARPAIR1` (threads t, t XOR 1, 2, 3).

## Board

`thread(t, program, data={}, group=0)`, `line_unit(u, ctrl=, div=, mid=, cfg=, ...)`,
`memory(address, words, group=)`, `pin(name, line=(unit,n), enable=, invert=, idle=0|1|"z")`,
`interrupts(events, errors)` adds up. `page(t)`: its data.

Change one protocol while others run: `new = board.copy()`, `new.drop_thread(0)`, `new.thread(...)`,
`new.plan(previous=board).apply(link, longest=16)`: 16-word writes let other tasks use `link`.

On a MicroPython host copy `quartet/__init__.py isa.py link.py board.py`; give `thread()` the loaded `--json`
dictionary.

## Never late

`python -m quartet.timing program.s` follows every path and gives the clocks left at each timed action and `waitt`: proved, can be late (with an example), needs an assumption, or not proved. Exit code 0: nothing is
open. Options: `-D`, `--pin`, `--paths`.

Assumptions go next to the instruction, and the report repeats them: `;@ r0 = 8..260`, `;@ r3 = now - 0..50`, `;@ wait ..90`, `;@ turns 8`, `;@ to a, b`, `;@ LU.TXE every 39`, `;@ LU.TXE is 0`, `;@ may be late`.
`;@ within 38 of LU.TXE` is checked. Examples: `verif/timing/examples.txt`.

## Watch out

- Registers and memory start unknown: set what you read.
- Finish with `jmp` or `ret`.
- Halting a thread leaves its line unit and data as they are. Programs begin with `LU.CTRL` and their ring pointers.
- Rings: check room for a whole frame, move the pointer after its last word.
- Run-time errors (`late lost deny illegal`): four bits per thread in `ERR`.
