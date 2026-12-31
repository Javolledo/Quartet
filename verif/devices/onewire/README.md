# 1-Wire and DS18B20 Device Models

Independent models of a 1-Wire bus controller (`OneWireController`), a DS18B20 digital thermometer (`Ds18b20`), an Overdrive-capable CRC-16 memory device (`OneWireOverdriveMem`), and a passive link/network checker (`OneWireChecker`) built from Analog Devices / Maxim AN126, AN187, AN27, and the DS18B20 / DS2431 datasheets.

## Capabilities

- Speeds: Standard speed and Overdrive speed (`0x3C` Overdrive Skip ROM, `0x69` Overdrive Match ROM, and Standard reset return).
- Reset and presence detect with configurable slave `tPDH` and `tPDL` limits.
- Read and write slots tested at both minimum and maximum slave sampling/release limits.
- Full AN187 binary tree ROM Search (`0xF0`) and Alarm Search (`0xEC`) across multiple devices sharing one wire.
- AN27 CRC-8 (`x^8 + x^5 + x^4 + 1`, reflected `0x8C`) and inverted CRC-16 (`x^16 + x^15 + x^2 + 1`, reflected `0xA001`, check residue `0xB001`).
- `Ds18b20`: family `0x28`, 9-byte scratchpad with CRC-8, `Convert T` (`0x44`) with busy polling, `Read`/`Write`/`Copy`/`Recall` scratchpad, `Read Power Supply`, and `TH`/`TL` alarm flags.

## Rules Checked

| Rule | Limit (Standard / Overdrive) | Standard & Section |
| :--- | :--- | :--- |
| `OW-RSTL` | Reset low `>= 480 us` (Std) / `48..80 us` (OD) | [AN126](https://www.analog.com/en/resources/technical-notes/1wire-communication-through-software.html) Table 2; [DS18B20](https://www.analog.com/media/en/technical-documentation/data-sheets/ds18b20.pdf) AC Characteristics; [DS2431](https://www.analog.com/media/en/technical-documentation/data-sheets/ds2431.pdf) |
| `OW-RSTH` | Reset high recovery window `>= 480 us` (Std) / `>= 48 us` (OD) | [AN126](https://www.analog.com/en/resources/technical-notes/1wire-communication-through-software.html) Table 2; [DS18B20](https://www.analog.com/media/en/technical-documentation/data-sheets/ds18b20.pdf) |
| `OW-PDH` | Presence-detect high delay `15..60 us` (Std) / `2..6 us` (OD) | [DS18B20](https://www.analog.com/media/en/technical-documentation/data-sheets/ds18b20.pdf) AC Characteristics; [DS2431](https://www.analog.com/media/en/technical-documentation/data-sheets/ds2431.pdf) |
| `OW-PDL` | Presence-detect low pulse `60..240 us` (Std) / `8..24 us` (OD) | [DS18B20](https://www.analog.com/media/en/technical-documentation/data-sheets/ds18b20.pdf) AC Characteristics; [DS2431](https://www.analog.com/media/en/technical-documentation/data-sheets/ds2431.pdf) |
| `OW-SLOT` | Total bit time slot `>= 61 us` (Std) / `>= 9 us` (OD) | [AN126](https://www.analog.com/en/resources/technical-notes/1wire-communication-through-software.html) Table 2; [DS18B20](https://www.analog.com/media/en/technical-documentation/data-sheets/ds18b20.pdf) |
| `OW-REC` | Inter-slot recovery high `>= 1 us` (Std and OD) | [DS18B20](https://www.analog.com/media/en/technical-documentation/data-sheets/ds18b20.pdf) AC Characteristics; [DS2431](https://www.analog.com/media/en/technical-documentation/data-sheets/ds2431.pdf) |
| `OW-WRITE-LOW` | Write-1 low `1..15 us` (Std) / `1..2 us` (OD); Write-0 low `60..120 us` (Std) / `6..16 us` (OD) | [AN126](https://www.analog.com/en/resources/technical-notes/1wire-communication-through-software.html) Table 2; [DS18B20](https://www.analog.com/media/en/technical-documentation/data-sheets/ds18b20.pdf); [DS2431](https://www.analog.com/media/en/technical-documentation/data-sheets/ds2431.pdf) |
| `OW-READ-LOW` | Read slot low `1..60 us` (Std) / `1..6 us` (OD) | [DS18B20](https://www.analog.com/media/en/technical-documentation/data-sheets/ds18b20.pdf) AC Characteristics; [DS2431](https://www.analog.com/media/en/technical-documentation/data-sheets/ds2431.pdf) |
| `OW-CRC8` | CRC-8 (`0x8C` reflected) valid on 64-bit ROM and DS18B20 9-byte scratchpad | [AN27](https://www.analog.com/en/resources/technical-notes/understanding-and-using-cyclic-redundancy-checks-with-maxim-1wire-and-ibutton-products.html); [AN187](https://www.analog.com/en/resources/app-notes/1wire-search-algorithm.html) |
| `OW-CRC16` | Inverted CRC-16 (`0xA001` reflected, residue `0xB001`) valid on memory scratchpad commands | [AN27](https://www.analog.com/en/resources/technical-notes/understanding-and-using-cyclic-redundancy-checks-with-maxim-1wire-and-ibutton-products.html) |

## Modeling Choices and Ambiguities

- **DS18B20 vs. Overdrive**: A real DS18B20 operates only at Standard speed. We model `Ds18b20` strictly at Standard speed (matching its datasheet) and provide `OneWireOverdriveMem` (DS2431-style) to test Overdrive mode (`0x3C`/`0x69`) and AN27 inverted CRC-16.
- **Parasite-power `tRSTL` upper bound**: DS18B20 footnote 13 warns that `tRSTL > 960 us` may cause a power-on reset under parasite power, whereas externally powered devices allow arbitrary `tRSTL >= 480 us`. `OneWireChecker` therefore enforces `tRSTL >= 480 us` in Standard mode and `48..80 us` in Overdrive mode.
- **Passive Read vs. Write slot classification**: On a single open-drain wire, a 30 us low pulse is legal for a Read-0 slot (slave holding bus low) but illegal for a Write slot. `OneWireChecker` decodes the ROM and function command state machine to apply `OW-WRITE-LOW` vs. `OW-READ-LOW` accurately.

## Running Self-Tests

```sh
.venv/bin/python verif/devices/onewire/run.py
```
