| Change | Fit always | Sometimes | Never | Bits | Delay, ns | Flip-flop, um2 | Latch, um2 | Own cell, um2 |
|---|---|---|---|---|---|---|---|---|
| `k=3 (random tables)` | 37 of 52 | `can hdlc hdlc_rx i3c_ctrl rz2_tx` | `ble_whiten can_crc enc4b5b_tx jtag_target nec_rx rz2_rx sent_rx spi_target4 tdm_slot usb` | 417 | 4.72 | 44,305 | 27,660 | 20,481 |
| `n=24 first=12 w=24 k=3 (random tables)` | 43 of 52 | - | `ble_whiten enc4b5b_tx jtag_target nec_rx rz2_rx sent_rx spi_target4 tdm_slot usb` | 665 | 4.92 | 76,289 | 49,744 | 38,295 |
| `n=32 first=16 w=0 k=3 (random tables)` | 42 of 52 | `eth` | `ble_whiten enc4b5b_tx jtag_target nec_rx rz2_rx sent_rx spi_target4 tdm_slot usb` | 961 | 5.65 | 148,319 | 109,959 | 93,415 |
| `n=12 first=6 k=5 (random tables)` | 47 of 52 | `lin uart` | `can_crc jtag_target usb` | 713 | 5.69 | 70,494 | 42,033 | 29,758 |
| `n=14 first=7 k=5 (random tables)` | 52 of 52 | - | - | 821 | 5.20 | 81,114 | 48,342 | 34,208 |
| `k=5 (random tables)` | 52 of 52 | - | - | 929 | 5.40 | 91,734 | 54,651 | 38,657 |
| `n=14 first=7 cnt=0 ce=0 k=5 (random tables)` | 46 of 52 | - | `can_crc enc4b5b_tx jtag_target sent_rx tdm_slot usb` | 786 | 5.23 | 77,267 | 45,892 | 32,361 |
| `cnt=0 ce=0 k=5 (random tables)` | 52 of 52 | - | - | 892 | 5.24 | 87,140 | 51,534 | 36,177 |
| `n=20 first=10 cnt=0 ce=0 k=5 (random tables)` | 52 of 52 | - | - | 1104 | 5.49 | 108,159 | 64,091 | 45,085 |
