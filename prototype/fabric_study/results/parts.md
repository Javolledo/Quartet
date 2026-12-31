| Change | Fit always | Sometimes | Never | Bits | Delay, ns | Flip-flop, um2 | Latch, um2 | Own cell, um2 |
|---|---|---|---|---|---|---|---|---|
| `prototype` | 41 of 52 | - | `can can_crc enc4b5b_tx hdlc i2s_target jtag_target ps2 sent_rx tdm_slot uart_parity usb` | 554 | 4.17 | 55,302 | 33,188 | 23,651 |
| `recommended` | 52 of 52 | - | - | 609 | 5.38 | 62,262 | 37,953 | 27,469 |
| ` (random tables)` | 52 of 52 | - | - | 609 | 5.12 | 62,583 | 38,274 | 27,790 |
| `cnt=0` | 46 of 52 | - | `can_crc nec_rx onewire_target sent_rx tdm_slot usb` | 593 | 4.95 | 59,744 | 36,073 | 25,864 |
| `ce=0` | 50 of 52 | - | `enc4b5b_tx jtag_target` | 588 | 5.07 | 60,254 | 36,783 | 26,660 |
| `cnt=0 ce=0` | 46 of 52 | - | `can_crc enc4b5b_tx jtag_target sent_rx tdm_slot usb` | 572 | 5.24 | 57,636 | 34,803 | 24,956 |
| `out2=0` | 49 of 52 | - | `can can_crc tdm_slot` | 609 | 4.53 | 62,126 | 37,817 | 27,332 |
| `inv=none` | 51 of 52 | - | `can_crc` | 605 | 5.19 | 61,705 | 37,556 | 27,140 |
| `bypass=0` | 51 of 52 | - | `jtag_target` | 608 | 5.12 | 62,150 | 37,881 | 27,413 |
| `bypass=0 pinq=0` | 50 of 52 | - | `can_crc jtag_target` | 608 | 5.33 | 61,879 | 37,610 | 27,143 |
| `dual=1 (random tables)` | 47 of 52 | `enc4b5b_tx irda jtag_target onewire sent_rx` | - | 609 | 5.01 | 62,161 | 37,851 | 27,367 |
| `cnt=2` | 51 of 52 | - | `enc4b5b_tx` | 625 | 5.22 | 64,171 | 39,223 | 28,463 |
| `ce=2` | 52 of 52 | - | - | 630 | 4.98 | 63,854 | 38,706 | 27,860 |
