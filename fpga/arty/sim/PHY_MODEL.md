# What the model of the PHY has to do

For the author of the model, who is not the author of the test. The part is the DP83848J of Texas Instruments, on an Arty A7-35T.
Source: data sheet SNLS250E (<https://www.ti.com/lit/ds/symlink/dp83848j.pdf>). The sections in brackets are its own. Board: schematic
of the Arty A7, revision E.0, sheet 8. Please read the data sheet and not our program: if this page and the data sheet differ, the data sheet is right, and please say so.

## Module

One SystemVerilog file for Icarus, `dp83848_model.sv`, with no other file of this repository:

| Port or parameter | Direction | Meaning |
|---|---|---|
| `x1` | in | the 25 MHz clock from the FPGA |
| `rst_n` | in | RESET_N |
| `mdc` | in | |
| `mdio` | inout | only ever driven by the PHY in an answer. The pull-up is in the bench |
| `tx_en` | in | must stay 0 |
| `strap_i[4:0]` | in | level of RXD_3, RXD_2, RXD_1, RXD_0, COL: the address, as it is at the end of a reset |
| `partner_on_i`, `partner_i[15:0]` | in | whether there is a partner on the cable, and the word that it advertises |
| `sent_o[15:0]`, `sent_valid_o` | out | the word that the partner got from this PHY, from the end of a negotiation until the next one starts |
| `link_o` | out | the link is up at this moment (not latched) |
| `errors_o` (integer) | out | number of rules below that were broken, each one also with `$display` and the time |
| `SECOND_NS` | parameter | length of a second in the simulation, for the negotiation only. Default 1e9. The bench uses less |

## Frames (6.4.3.2, 6.4.3.3)

- `01`, opcode (`10` read, `01` write), 5 bits of PHY address, 5 of register, turnaround, 16 bits. MSB first. The PHY takes MDIO at the rise of MDC.
- Nothing is answered after a reset until 32 ones have come. Then a preamble is not needed any more, one idle bit is enough, until a wrong start, opcode or turnaround. After one of those, 32 ones again.
- In a read nobody drives the first bit of the turnaround. The PHY drives 0 in the second one, then the 16 bits, and lets go.
- It changes MDIO 0 to 30 ns after the rise of MDC (T2.3.1). Please make the time a parameter, with 30 as the default.
- A frame for another address is followed but never answered, and a write to it changes nothing.

## Registers (6.6.1, tables 6-9 to 6-18 and 6-24)

After a reset, with the straps of the board:

| Number | Name | Value | Behaviour |
|---|---|---|---|
| 0 | BMCR | `3100` | Bit 15 resets everything and clears itself in about 1 µs. Bit 9 restarts the negotiation and clears itself once it has begun; ignored if bit 12 is 0. Bit 11: power down. Bits 6 to 0 read 0. The sheet gives no default for bits 13 and 8: 1 is our guess |
| 1 | BMSR | `7849` | Read only. Bit 5: negotiation complete. Bit 2: link, **latched low**: after a loss it reads 0 once, and only the next read gives the present state. With link and complete `786D` |
| 2 | PHYIDR1 | `2000` | Read only |
| 3 | PHYIDR2 | `5C90` | Read only. Bits 3 to 0 are the revision |
| 4 | ANAR | `01E1` | Writable except bits 14 and 9, which read 0. Bits 11 ASM_DIR, 10 PAUSE, 8 100 full, 7 100 half, 6 10 full, 5 10 half, 4 to 0 selector. A write is not seen by the partner before a restart |
| 5 | ANLPAR | `0000` | The word of the partner, after a negotiation. Bit 14 (acknowledge) is then 1 |
| 6 | ANER | `0004` | Bit 0: the partner negotiates. Bit 1: page received, cleared by a read. Bit 3: the partner has next pages |
| 7 | ANNPTR | `2001` | |
| 16 | PHYSTS | | Bit 0: link, the same as in register 1 but **not latched**. Please take the other bits from table 6-18 |
| 20, 21 | FCSCR, RECR | `0000` | Counters, 8 bits |
| 25 | PHYCR | `8001` | Bits 4 to 0: the address that was strapped. Bit 5 is 0: R194 pulls CRS down |

The others may read 0, but please count reads of them in a `$display`.

## Negotiation (6.3.1.1 to 6.3.1.5)

- It starts by itself after a reset, with bit 9 of register 0, and after a loss of link.
- At the start the link goes down and the PHY is silent for about 1.5 s. The whole takes 2 to 3 s more: with a random length in that range.
- At the end the partner has `sent_o`, which is register 4 **as it was when the PHY began to talk**, and register 5 has the word of the partner.
- The link comes up if both have one of bits 8 to 5 in common. If not, no link and not complete, and it starts again and again. What register 5 reads in between is not in the sheet: please leave the word of the partner there.
- Without a partner nothing ends, and register 5 stays at 0.

## Rules that count as an error

1. `rst_n` low for less than 1 µs, or `x1` not running at 25 MHz (period 40 ns ± 1) during it (T2.2.4).
2. A frame that begins less than 3 µs after the end of a reset (T2.2.1), or less than 167 ms after `x1` began to run (T2.1.1). The 167 ms follow `SECOND_NS`.
3. MDIO that changes less than 10 ns before or after the rise of MDC while the station drives it (T2.3.2, T2.3.3).
4. MDC faster than 25 MHz (T2.3.4).
5. MDIO driven by the station while the PHY drives it, or X on MDIO at a rise of MDC after the first reset.
6. `tx_en` at 1 or X after the first reset.
7. A write to registers other than 0 and 4, or to register 0 with any bit that is not 12, 9, 13 or 8. Our test never needs it.

## Faults to choose

A parameter `FAULT`, 0 by default, so that the test can show that it notices them: 1 the restart is ignored; 2 register 4 is written but the old word is sent;
3 bits 6 and 7 of register 4 are swapped on the way to the partner; 4 the PHY answers at address 0 instead; 5 the last bit of a read is wrong; 6 writes are ignored.
