# 52 functions for one eFPGA

They chose the size of the eFPGA: each one fits into 16 LUTs, or says how it is divided. All are proved equivalent to their Verilog. They were never on wires: copy an idea from here and a whole protocol from
[`examples/`](../../examples). The header of each file says its pins, `DIV`, `MID` and tags.

| For | Files |
|---|---|
| Serial, one clock for both ends | `spi_ctrl`, `spi_target` (mode 0), `spi_ctrl4`, `spi_target4` (all modes), `qspi_lo` + `qspi_hi`, `jtag_ctrl`, `jtag_target`, `swd`, `biss`, `ps2` |
| Serial, no clock | `uart`, `uart_parity`, `lin`, `irda`, `can`, `can_crc`, `usb`, `usb_rx`, `usb_tx`, `hdlc`, `hdlc_rx`, `hdlc_tx` |
| Open drain | `i2c_ctrl`, `i2c_target`, `i3c_ctrl`, `onewire`, `onewire_target` |
| Line codes, both directions | `eth` (Manchester), `bmc`, `fm0`, `dman`, `miller`, `dali`, `mlt3` |
| Line codes, one direction | `enc4b5b_tx`, `spdif_tx`, `iso14443_tx`, `mlong_tx`, `mlong_rx`, `rz2_tx`, `rz2_rx` |
| Time between edges | `ws2812`, `nec_rx`, `sent_rx` |
| Audio | `i2s_ctrl`, `i2s_target`, `tdm_slot` |
| Counting and filters | `quad`, `quad_filter`, `glitch`, `ble_whiten` |

## Three ways that come back again and again

**The clock is in the data.** The receive bit timer measures the time since the last edge: `restart` at each edge, and `rx_mid` and `rx_end` are the two limits that tell a short interval from a long one. It follows a source with another clock, and the polarity
does not matter. `bmc.v` in the smallest form, [S/PDIF](../../examples/spdif/spdif_rx.v) with three lengths, [10BASE-T](../../examples/eth10/eth10.v) at 6 clocks per bit.

**A bit that is not a whole number of clocks.** `DIV` is a whole number. For 9.77 clocks set `TXSYNC`, so that the transmitter follows the receive bit timer, and `MID` = 0. A `restart` while that timer is still at 0, which is while `rx_mid` is 1, makes this bit one clock longer.
A pattern of a few bits gives the average, and every edge is at most one clock away from its place: [S/PDIF](../../examples/spdif/spdif_tx.v), 48 kHz with 370 ppm of error.

**Counting.** The one hard counter, with its limit as a parameter. `clr` acts in any clock, or with `CLR_EN` = 1 only in a clock with `en`:

```verilog
wire [3:0] n;
wire last;
fabric_counter #(.LIMIT(4), .CLR_EN(0)) u_n (.clk(clk), .rst_n(rst_n), .en(step), .clr(again), .q(n), .tc(last));
```

A `.v` file takes no parameters or defines from outside. What changes while it runs, such as a mode, comes in `tag`, which the thread gives with each word.
