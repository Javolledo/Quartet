| Change | Fit always | Sometimes | Never | Bits | Delay, ns | Flip-flop, um2 | Latch, um2 | Own cell, um2 |
|---|---|---|---|---|---|---|---|---|
| `n=14 first=5 (random tables)` | 45 of 52 | `enc4b5b_tx lin onewire uart uart_parity` | `can_crc jtag_target` | 541 | 4.89 | 55,829 | 34,234 | 24,920 |
| `n=14 first=7 (random tables)` | 44 of 52 | `enc4b5b_tx lin mlong_rx onewire uart uart_parity` | `can_crc jtag_target` | 541 | 5.02 | 55,280 | 33,685 | 24,372 |
| `n=14 first=9 (random tables)` | 45 of 52 | `enc4b5b_tx lin onewire uart uart_parity` | `can_crc jtag_target` | 541 | 5.06 | 55,391 | 33,796 | 24,482 |
| `first=4 (random tables)` | 43 of 52 | `can_crc enc4b5b_tx jtag_target lin mlt3 onewire uart uart_parity` | `tdm_slot` | 609 | 4.95 | 62,549 | 38,240 | 27,755 |
| `first=6 (random tables)` | 46 of 52 | `jtag_target lin mlt3 onewire uart uart_parity` | - | 609 | 4.95 | 62,687 | 38,378 | 27,893 |
| ` (random tables)` | 52 of 52 | - | - | 609 | 5.12 | 62,583 | 38,274 | 27,790 |
| `first=10 (random tables)` | 51 of 52 | `mlt3` | - | 609 | 5.07 | 62,032 | 37,722 | 27,238 |
| `first=12 (random tables)` | 48 of 52 | `enc4b5b_tx mlt3 nec_rx` | `tdm_slot` | 609 | 5.17 | 61,974 | 37,665 | 27,180 |
