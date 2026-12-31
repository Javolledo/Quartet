# PS/2 Device Models

Independent models of a PS/2 keyboard/mouse device (`Ps2Device`), PS/2 host (`Ps2Host`), and passive protocol/timing checker (`Ps2Checker`) built from the IBM PS/2 Hardware Interface Technical Reference.

## Capabilities

- Open-collector two-wire bus (`DATA` and `CLK`, idle high with pull-ups).
- Device-generated clock across the full 10 kHz to 16.7 kHz range (`30..50 us` low and `30..50 us` high).
- Bidirectional transfers:
  - Device-to-Host: 11-bit frames (Start `0`, 8 data bits LSB first, Odd parity, Stop `1`), sampled on `CLK` falling edge.
  - Host-to-Device: Request-to-Send (`>= 100 us` `CLK` inhibit, `DATA` low, `CLK` release), 10 clocks sampled on `CLK` rising edge, plus 11th clock `ACK` bit driven low by device.
- Host inhibit both at idle and mid-frame (abort and automatic device retransmission).
- Independent `Timebase` (ppm and jitter) per endpoint and error injection for every rule.

## Rules Checked

| Rule | Limit | Standard & Section |
| :--- | :--- | :--- |
| `PS2-CLK-LO` | Clock low duration `30..50 us` (10–16.7 kHz clock) | [IBM PS/2 Hardware Interface Technical Reference](https://archive.org/details/ibm_ps2_hardware_interface_technical_reference) Keyboard & Auxiliary Device Interface, Timing Table (`T3`) |
| `PS2-CLK-HI` | Clock high duration `30..50 us` (10–16.7 kHz clock) | [IBM PS/2 Hardware Interface Technical Reference](https://archive.org/details/ibm_ps2_hardware_interface_technical_reference) Timing Table (`T4`) |
| `PS2-SETUP` | Data setup before sampling clock edge `>= 5 us` | [IBM PS/2 Hardware Interface Technical Reference](https://archive.org/details/ibm_ps2_hardware_interface_technical_reference) Timing Table (`T1`) |
| `PS2-HOLD` | Data hold after sampling clock edge `>= 5 us` | [IBM PS/2 Hardware Interface Technical Reference](https://archive.org/details/ibm_ps2_hardware_interface_technical_reference) Timing Table (`T2`) |
| `PS2-START` | Start bit must be `0` | [IBM PS/2 Hardware Interface Technical Reference](https://archive.org/details/ibm_ps2_hardware_interface_technical_reference) Data Stream Format |
| `PS2-PARITY` | Odd parity over 8 data bits + parity bit | [IBM PS/2 Hardware Interface Technical Reference](https://archive.org/details/ibm_ps2_hardware_interface_technical_reference) Data Stream Format |
| `PS2-STOP` | Stop bit must be `1` | [IBM PS/2 Hardware Interface Technical Reference](https://archive.org/details/ibm_ps2_hardware_interface_technical_reference) Data Stream Format |
| `PS2-ACK` | Device must pull `DATA` low (`0`) during the 11th clock of a Host-to-Device transfer | [IBM PS/2 Hardware Interface Technical Reference](https://archive.org/details/ibm_ps2_hardware_interface_technical_reference) Host-to-Device Communication |
| `PS2-INHIBIT` | Host Request-to-Send must hold `CLK` low `>= 100 us` before releasing `CLK` with `DATA` low | [IBM PS/2 Hardware Interface Technical Reference](https://archive.org/details/ibm_ps2_hardware_interface_technical_reference) Inhibit & Request-to-Send |

## Modeling Choices and Ambiguities

- **Clock frequency vs. half-periods**: Enforcing both `CLK` low and `CLK` high in `[30, 50] us` guarantees the full period stays in `[60, 100] us` (`10.0–16.67 kHz`) while keeping low/high rules cleanly orthogonal.
- **Passive discrimination of Inhibit vs. Device-to-Host**: On a shared open-collector bus without direction pins, a `CLK` falling edge from idle could start either a Device-to-Host frame (`DATA=0`, `CLK` low `30..50 us`) or a Host Inhibit/RTS (`DATA=1` initially, `CLK` low `>= 100 us`, optionally followed by `DATA=0` before `CLK` rises). `Ps2Checker` resolves the direction on the `CLK` rising edge.

## Running Self-Tests

```sh
.venv/bin/python verif/devices/ps2/run.py
```
