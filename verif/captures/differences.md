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

**13. Corrected: a real AM2301 was not understood.** `am230x/am2301/*` (five). It sends 64 bits: the five bytes and 24
zeros. `read()` took the last 40 bits and gave `None` for every answer. Smallest cut: one answer, `am2301_24mhz` from
0.207570 s. Now it takes 24 zeros more, and nothing else, and waits longer. The data sheets say 40 bits (AM2301A, 5.2),
so this limit comes from the AM2301 of the recordings.

**14. Corrected: the EM4100 reader did not take the pulses of a real reader module.** `rfid/em4100/*`, 7 of 16. An
RDM630 gives half bits of 151 to 191 us and whole ones of 321 to 354 or 642 us. Ours took 192 to 320 and 410 to 614 us.
Smallest cut: one pulse of 176 us in `em4100_8400043916` at 0.069090 s. The border is now in the middle, 384 us, which
is 48 cycles of the field (EM Microelectronic, AN604010), and the ends, 128 and 640 us, are as far from 256 and 512 us
as the border: no document gives them. One of 16 still differs: in `em4102_24003dab13` a pulse of 94 us at 0.327263 s,
in the last bit of the last number, 0.5 ms before the recording ends, is too short for us. sigrok has no limit there.

**15. Corrected: the PDI device did not leave the programming mode as an XMEGA does.** `avr_pdi/*` (three). Smallest cut:
`STCS STATUS, 0x00` and `LDCS STATUS` in the identify capture at 0.023727 s: the XMEGA answers `00`, we answered `02`. It
was the only answer that differed of 1153, 1042 and 30. `target.s` waited for a 1 in NVMEN. The manual (XMEGA AU 8331F,
32.7.1) says that writing NVMEN disables the interface, whatever the value.

**16. Corrected: the Qi charger lost packets of real telephones.** `qi/*`, 6 of 24 and 2 of 18. (a) A level of 625 to
900 us before the preamble spoiled the message: 740 us in nexus5 at 0.424890 s. Now a level longer than a bit ends the
message (a bit is 500 us within 4 %, Qi 1.2.3, 5.2.2; the 625 us are ours, as before). (b) Two equal half bits before
the preamble were taken for the start bit: nexus5 at 2.151220 s, samsung5 at 0.412396 s. Now the start bit is the first
one behind four ones, as Qi 1.2.3, 5.2.2.4 asks of a transmitter.

**17. Corrected: the SWIM device did not answer the entry of a real ST-Link.** `swim/*` (four). Its four pulses of 750
Hz and four of 1.5 kHz have periods of 1333 and 667 us. Ours took 800 to 1070 and 400 to 670 us. Smallest cut: the first
10.2 ms of `flash_prog/sample1`. The device looked at the times, and has to look at the ratio of the two frequencies
(UM0470, 3.2). Now each period is compared with the one before, within 1/8, which is ours. The cases `:entry` play the
entry at 3/4 of its length, and are equal too.

**18. Corrected: the FlexRay receiver went on after the end of a dynamic frame.** `flexray_2s16_1d2_one_cycle` at 0.000122 s.
After the frame the sender holds the bus low for its trailing sequence (FlexRay 2.1A, 3.2.1.1.5). We took it for a new
frame, read the idle bus as bytes `FF`, wrote over the frame that the host had not read, and lost the next one:
`flexray_coldstart_..._multiple_cycles` had 28 good frames of 32 and 48 false errors. `flexray.v` did not look at the second
bit of the byte start sequence, which has to be 0 (3.2.6.3).

**19. Corrected: the SD card in SPI mode checked a CRC that hosts do not send.**
`write_single_block/data_transfer_complete_*`, after the block: `FF FF`, and the card takes it, also the real one
(0.004283 s). Ours refused the block. In SPI mode the CRC is off until `CMD59` (SD physical layer 3.01, 7.2.2), which
our card did not know. Now it does, and our host sends it.

**20. Corrected: a pulse on CE with one clock changed our SDA2506.** `blaupunkt-start-*` (four), 0.0098 s in `-unknown`: the
radio is switched on, CE falls after one clock, and we wrote or erased address 0. Nobody reads that byte in the captures,
and every byte read was equal. `sda.s` began when CE fell. The data sheet (Siemens SDA 2506-5, 06.94, "Reset") wants a
whole clock pulse after that, and the radio gives none there. Our controller did not give it either, and now it does.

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

**21. Corrected: `led/ws2812b_neopixel24/ws2812b_neopixel24_4mhz_verylong`, 60 of 300 pictures lacked a lamp.** At 4 MHz, 246 bits of
1.25 us were recorded with 1.0 us (first at 0.019098 s), and the thread lost one where a word ends. Now the line unit takes the bits
(`examples/pulse_family/led.v`).

**22. `led/ws281x/ws281x_4ch_5mhz` and its snippet: sigrok is wrong.** A 1 was recorded with 0.6 us, and sigrok wants
0.625. The chip reads full colours (`ffff00`), sigrok `7efb00`.

**23. `ac97/realtek_alc655/*` (three): bit 7 of the samples.** SDATA_IN falls in the same sample of 20 ns as BIT_CLK, where
both take it. The chip reads the level before, sigrok the one after. sigrok itself jumps between `0x32x` and `0x3Ax`.

**24. `ir/rc-5/.../vcr_philips_0082_button1_hold_one_bogus_packet:carrier`: the chip reads one key more.** The receiver
module split pulses of the packet at 0.375200 s, and sigrok reads that wire. The light is whole, and the chip reads it.

## The capture cannot be replayed as it is

**10. PS/2 with a host that inhibits: every frame is reported broken.** `ps2/keyboard/ps2_keyboard_asdfgh`, first at
0.14935 s. The recorded host pulls CLK low 0.75 us after the 11th pulse, for 505 us. The chip wants CLK high for 2 us
(its filter) to end the frame. A host may inhibit then, and a keyboard never does this by itself. In a real system the
chip is that host and nobody else drives CLK. Without the inhibit pulses all 18 codes are equal. Limit to keep in
mind: the program cannot listen next to another host.

**11. Six captures of `spi/allmodes/*_trigger_clk_*_ok`: the chip counts one command more.** The capture begins inside a
select (0 s). sigrok needs the fall of the select; the chip took the 7 clocks that remain as a command and counted it.
No register changed. The program now counts from eight clocks on, and the six are equal.
Since 2 January the sensor waits after a start until it has seen the select high, so the bench keeps the select high until
the recording begins. Nine recordings begin inside a select.

**25. What sigrok reads wrong or not at all.** `witness.py` goes around it. J1850: an exception at the end of frames of
mode 1. SWIM: the reset by the programmer is called a synchronization. T55xx: a reset at 2.426500 s, where the field goes
off after two zeros (`t5557_write:2`, different). DCF77: two parts of a disturbed second are two bits. MAX72xx: the
first 16 bits of a select that is too long.

**26. Played in part, or not at their speed.** DCF77 a thousand times faster, with the program told so. TDM with 8 channels
at 48 kHz, not 96. The SD write at 2 MHz, not 2.4. AC'97 in parts of seven frames, from where SYNC of the chip
fits. SD mode up to 1.428300 s, where the card changes to High Speed.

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
