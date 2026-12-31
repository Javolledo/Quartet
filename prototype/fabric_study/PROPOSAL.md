# Proposal for section 10 of the specification

`N_LUT` = **16** with latches: 609 bits in `N_CFG` = 39 words, 37,950 um2 and 5.4 ns before layout. Reasons: [README.md](README.md).
[`rtl/block.v`](rtl/block.v) is a working model, and [`tables/`](tables) has these tables as constants. Section 9 does not change.

## 10. eFPGA

N = `N_LUT` elements, each with a table of four inputs (LUT) and a flip-flop, and one 4-bit counter. Elements 0 to N/2 - 1 are the **first level**.
Only the second level can read a LUT without its flip-flop, and only of the first. So no signal crosses more than two LUTs, and no configuration
makes a loop. A configuration of zeros gives zeros.

**Sources**

| Number | Signal |
|---|---|
| 0 to 16 | `fab_in_t` from bit 0: `pin[3:0] tx_bit tx_end tx_half tx_act rx_mid rx_end crc_msb rx_hunt rx_last tag[3:0]` |
| 17, 18 | `pin_q[1:0]`: `pin[1:0]` one clock later. Made here. The only flip-flops that also run while `FABEN` is 0 |
| 19 + e | Element e |
| 19 + N + b | Counter: bits `q[3:0]` for b = 0 to 3, `tc` for b = 4 |

`y[e]` is the LUT of element e if `COMB[e]` = 1, else its flip-flop. As a source, element e is `y[e]` if e is of the first level and who looks is of the
second level or a control. Else it is the flip-flop.

**Inputs of an element.** Input i of element e has a selector v of four bits. With d = e div 4, and lists that keep the order of the text:

| v | Source |
|---|---|
| 2h, 2h + 1, h = 0 to 3 | The entries of group h at positions (i - h·d) mod 4 and (i - h·d - 1) mod 4, the lower position first |
| From 8 | The entries of T at the positions t with (t + e) mod 4 = i |
| The last s, up to 15 | With A = the entries of T where (t + e) mod 4 = (i + 2) mod 4: A[(d·s + m) mod size of A], m = 0 to s - 1 |

Groups: 0 = {0, 1, 17, 18}, 1 = {4, 5, 6, 7}, 2 = {8, 9, 13, 14}, 3 = {2, 3, 15, 16}.
T = {counter 0 to 4, `crc_msb`, `rx_hunt`, `rx_last`, elements 0 to N - 1}. For N = 16, s = 2.

**Flip-flop.** While `FABEN` is 0 it becomes 0. Else, if `CE[e]` = 0 or the control `ce` is 1, it takes the LUT. The table is read at the address {input 3, 2, 1, 0}.

**Outputs.** Output j is bit j of `fab_out_t`. Selector 0 is the constant 0. Selectors 1 to 7 are y of the elements (j + a) mod N in increasing order, with
a in {0, 1, 3, 5, 9, 10, 12} for N = 16 (others: `tables/`). `rx_bit` also has 8 = `pin_q[0]` and 9 = `pin_q[1]`. The four lines have an inversion bit after the selector.
All outputs are 0 while `FABEN` is 0.

**Controls.** Each has a selector of four bits and an inversion bit. 0 is the constant 0. For `count` and `ce`, 1 to 4 are `tx_end tx_act rx_mid rx_end`. For
`clear`, `pin[0] tx_bit tx_act pin_q[0]`. For all of them, 5 to 15 are elements 0 to 10.

**Counter.** `tc` = (q == `LIMIT`). In each clock, the first that applies:

1. `FABEN` = 0, or `clear` and (`count` or not `CLRCNT`): q = 0.
2. `count` and not `tc`: q = q + 1.
3. `count` and `tc`: q = 0, or it stays if `SAT`.

**Configuration words** for N = 16. For another N, elements take 2N, and `COMB` and `CE` one each (two if N > 16)

| Word | Content |
|---|---|
| 2e | Truth table of element e |
| 2e + 1 | Selectors of its inputs 0 to 3, input 0 in 3:0 |
| 32, 33 | `COMB`, `CE`, bit e for element e |
| 34 to 36 | Outputs 0 to 11, four bits each, from 3:0 of word 34 |
| 37 | 3:0 output 12. 7:4 `LIMIT`. 8 `SAT`. 9 `CLRCNT` |
| 38 | 4:0 `count`. 9:5 `clear`. 14:10 `ce` |

Other bits do not exist.

## What fits

All 52 functions fit in N = 16, proved equal to their Verilog.

| Protocol | Units |
|---|---|
| UART, LIN, IrDA, DALI, 1-Wire, PS/2, WS2812, SENT, NEC, quadrature, glitch filter | 1 |
| Both ends of SPI, I2C, I2S and JTAG. I3C writes, TDM slot, BiSS-C, SWD | 1 |
| HDLC, 10BASE-T, USB low speed, CAN with CRC, two-wire return-to-zero, Manchester with a long sync | 1 |
| Biphase mark, FM0, Miller, differential Manchester, MLT-3, BLE whitening. Transmit only: S/PDIF, 4B5B, ISO 14443 | 1 |
| Quad SPI, transmit | 2, for its five lines. Each half was tested alone |

**CAN needs 16 LUTs, not 22 to 24**, with stuffing, arbitration, synchronisation, stuff error and CRC. Without counter and `ce`, 19.
`restart` cannot limit the phase correction (SJW).

## Steps of `N_LUT`

| N | Bits, words | Latch, um2 | Flip-flop, um2 | Lost at this step |
|---|---|---|---|---|
| 20 | 745, 49 | 46,580 | 76,310 | Nothing |
| 16 | 609, 39 | 37,950 | 62,260 | Only the margin: CAN and JTAG target use all 16 |
| 14 | 541, 35 | 33,660 | 55,250 | JTAG target, CAN with CRC (without CRC it fits) |
| 12 | 473, 31 | 29,460 | 48,340 | CAN, 4B5B, TDM slot, USB with both directions in one unit |

**`N_LUT` does not decide the number of clusters:** from 16 to 12, two clusters save 0.034 mm2. Flip-flops instead of latches cost 0.097 mm2.
