# Differences

Times are from the start of the capture. Capture names are paths in sigrok-dumps without `.sr`.

## Our programs were wrong

The text of each one is the fault as it was found.

**1. Corrected: the SPI target took address bit 1 as bit 0 when the clock is slow.** `spi/max7219/max7219` and `_4x_cascaded_chips`.
Smallest cut: one select of 16 clocks, `09 FF` (0.002850 s in the single chip) writes register `0x08`, not `0x09`.
With an ideal controller in mode 0, writes and reads go to the wrong register at 50, 100, 250, 500, 800, 1000 and
1500 kHz and are right at 2000 and 3000 kHz. At 50 kHz a read of `0x21` returns `0x20`. The README states 50 kHz to
3 MHz. `spi_target.s` samples MOSI (`tstp MOSI, 1`) soon after the 7th rising edge, but A0 is only put on MOSI at the
following falling edge and is valid at the 8th rising edge (LIS3DH data sheet, SPI write and read protocol). The
test at 50 kHz reads `0x0F` only, where bits 1 and 0 are equal. The max7219 clock (30 kHz) is under the stated range,
but the fault does not depend on that.

**2. Corrected: the log of the SPI tap said 4 bytes for a command with 3.** `spi/spiflash/adesto_at25sf041/adesto_at25sf041`,
0.719023 s: `9Fh` (read ID) and 3 bytes. Smallest cut: that select alone. It happens for any opcode without address
that has bit 3 set (`9Fh`, `ABh`, `5Ah`, `4Bh`, `0Fh` tried) followed by exactly 3 bytes. In `spi_tap.py`, `_decode`
applies the fast-read bit and its clamp to these opcodes too. A JEDEC ID is 3 bytes (W25Q64JV data sheet, `9Fh`).
The bytes on MISO are right.

**3. Corrected: a STOP inside the acknowledge clock made the I2C target on one thread miss the next transfer.**
`i2c/rding_temper/*` (four captures, first missed address at 0.008100 s in `_snippet`),
`eeprom_24xx/siemens_sla24c02-s-3` (0.866898 s) and `st_m24c02` (0.754267 s). The controller acknowledges the last byte
of a read and raises SDA in the same SCL high. `target.s` waits there for SCL to fall without watching for START or STOP,
and sleeps through the next START. Where every read ends so, it never answers again. Smallest cut: a read of one byte
ended so, then an address (ideal controller at 100 kbit/s). With the line unit (`speed` above 400,000) all pass. The
controller is wrong (UM10204, 3.1.6: a controller that receives does not acknowledge its last byte), and so are we
(3.1.10: a device resets on any START, also one out of format).

**4. Corrected: the I2C target on one thread held SDA through a STOP, and stored the next address as data.**
`i2c/eeprom_24xx/microchip_24aa025uid/24aa025uid_bytewrite128_6ms_delay`, 1.310708 s. Smallest cut: that transfer
alone, `A0 4B 4B`, wrong at 9 of 12 phases of the chip clock, right at all 12 with the line unit. After an odd register
the program is still storing when the ninth clock falls, releases the acknowledge one clock late, and the STOP cannot
happen. Registers `4C` to `4E` then get `A0 4C 4C`. The controller runs 400 kHz with SCL low for 1.0 to 1.25 us
(4 MHz samples; UM10204 asks 1.3), so it is slightly out, but the damage is silent. Ideal controllers up to 418 kbit/s
with 1.3 us low pass.

**5. Corrected: the LIN responder refused all 58 responses of a slow node.** `uart/lin/lin_generated/stress`, first at
0.200009 s: 4 data bytes take 82.8 bit times, and the responder gave them 1.4 x 10 x (4 + 1) = 70. All 58 take 1.55 to
1.66 times the nominal time. LIN 2.2A, 2.3.2, leaves that maximum to the tools that test a network: nodes do not check
it, and take a frame up to the next break.

## The capture is outside its standard, or too coarse

**6. UART glitches: sigrok reads another byte.** A pulse of one sample (0.5 us) falls on the instant where sigrok
samples. The file name gives the byte, and the chip reads it.

| `uart/errors/...` | Pulse at | Chip | sigrok |
|---|--:|---|---|
| `glitch_0x0a`, RX | 33 us | `0A` | `0E` |
| `glitch_0x45_2`, RX | 78 us | `45` | `C5` |
| `glitch_0x53`, RX | 76 us | `53` | `D3` |
| `glitch_0x4f_0x4b_0x0a`, TX | 181 us, in the start bit | `0A` | frame error, then `85` |

The chip samples less than 1 us away from the pulse, so do not read this as immunity to glitches.

**7. `spi/spi_atmega32/spi_atmega32_11`: chip counts 300 selects, sigrok 65 bytes.** 235 selects rise in the same 2 us
sample as the 8th clock edge (first one: select at 0.000396 s). sigrok drops that edge; the chip sees 7 clocks or more
and counted the command. No data byte is lost: there is none after the first. The program now counts from eight clocks
on, and the capture is equal.

**8. Melexis: the chip acknowledges bytes that nobody acknowledged.** `i2c/melexis_mlx90614/` `_5s_24deg` and
`_60s_26deg_34deg`. The controller sends the address `00` with the write bit and then reads the temperature. By the
address it is a write, so the chip acknowledges each byte (UM10204, 3.1.10): it is right. In the 60 s capture sigrok
also misses a STOP after SCL was held for 2.3 s, and counts one acknowledge a clock early (24.105107 s).

**9. Mouse: the wires carry something else.** `i2c/eeprom_24xx/microchip_24aa16/microsoft-wireless-optical-mouse-init`,
from 0.142 s. A "write" to `0x52` where 1031 of 1538 bytes are not acknowledged and the controller goes on is not I2C
(3.1.6: STOP or repeated START). The transfers of the EEPROM at `0x50` are equal.

## The capture cannot be replayed as it is

**10. PS/2 with a host that inhibits: every frame is reported broken.** `ps2/keyboard/ps2_keyboard_asdfgh`, first at
0.14935 s. The recorded host pulls CLK low 0.75 us after the 11th pulse, for 505 us. The chip wants CLK high for 2 us
(its filter) to end the frame. A host may inhibit then, and a keyboard never does this by itself. In a real system the
chip is that host and nobody else drives CLK. Without the inhibit pulses all 18 codes are equal. Limit to keep in
mind: the program cannot listen next to another host.

**11. Six captures of `spi/allmodes/*_trigger_clk_*_ok`: the chip counts one command more.** The capture begins inside a
select (0 s). sigrok needs the fall of the select; the chip took the 7 clocks that remain as a command and counted it.
No register changed. The program now counts from eight clocks on, and the six are equal.

## The recorded device is not our device

**12. The recorded device refused, our chip has no reason to.** It acknowledges its address while the real part is busy
writing or computing, and takes bytes that the real part has no register for. Both are right.

| `i2c/` capture | Refused by the device |
|---|---|
| `24aa025uid_seqrndread128_bytewrite128_..._1ms`, `2ms`, `3ms` | 96, 64, 64 addresses (write cycle) |
| `ad5258_..._readback_nack...` (three) | 26, 26, 2 addresses (EEPROM write) |
| `atecc508a_snippet`, `atsha204a_snippet` | 5 and 5 addresses (asleep or busy) |
| `acer_al711`, `st_m24c02` (2.574825 s) | 1 address each |
| `hdcp` | 2 addresses, 2 bytes |
| `8564je_..._lots_reads` (two) | 1 byte each, the 20th of a write |
