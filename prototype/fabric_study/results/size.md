| Change | Fit always | Sometimes | Never | Bits | Delay, ns | Flip-flop, um2 | Latch, um2 | Own cell, um2 |
|---|---|---|---|---|---|---|---|---|
| `n=12 first=6` | 46 of 52 | - | `can can_crc enc4b5b_tx jtag_target tdm_slot usb` | 473 | 5.26 | 48,341 | 29,460 | 21,317 |
| `n=14 first=7` | 50 of 52 | - | `can_crc jtag_target` | 541 | 5.28 | 55,250 | 33,655 | 24,341 |
| `n=15` | 50 of 52 | - | `can_crc jtag_target` | 575 | 5.01 | 58,494 | 35,542 | 25,643 |
| `recommended` | 52 of 52 | - | - | 609 | 5.38 | 62,262 | 37,953 | 27,469 |
| `n=18 first=9` | 52 of 52 | - | - | 677 | 5.04 | 69,192 | 42,168 | 30,513 |
| `n=20 first=10` | 52 of 52 | - | - | 745 | 5.05 | 76,313 | 46,575 | 33,749 |
| `n=24 first=12` | 50 of 52 | - | `sent_rx ws2812` | 881 | 5.07 | 89,630 | 54,464 | 39,296 |
| `n=32 first=16 (random tables)` | 42 of 52 | `ble_whiten eth i3c_ctrl mlt3 onewire quad ws2812` | `i2c_target rz2_rx spi_target4` | 1153 | 5.20 | 117,632 | 71,608 | 51,758 |
| `cnt=0 ce=0` | 46 of 52 | - | `can_crc enc4b5b_tx jtag_target sent_rx tdm_slot usb` | 572 | 5.24 | 57,636 | 34,803 | 24,956 |
| `n=18 first=9 cnt=0 ce=0` | 48 of 52 | - | `can_crc enc4b5b_tx tdm_slot usb` | 638 | 5.12 | 64,547 | 39,080 | 28,096 |
| `n=20 first=10 cnt=0 ce=0` | 51 of 52 | - | `enc4b5b_tx` | 704 | 5.10 | 71,385 | 43,284 | 31,164 |
| `n=24 first=12 cnt=0 ce=0` | 52 of 52 | - | - | 836 | 4.80 | 84,592 | 51,222 | 36,829 |
| `n=32 first=16 cnt=0 ce=0 (random tables)` | 48 of 52 | `i3c_ctrl jtag_target rz2_rx spi_target4` | - | 1100 | 5.10 | 111,324 | 67,415 | 48,478 |
