# SPI controller: what the standard asks, and where it is checked

The rows were written from the documents below, before the tests of `examples/spi` were read. The last column was filled in later (see the history of this file).

Sources:

- **BG**: SPI Block Guide V03.06 (Motorola/Freescale S12SPIV3), sections 4.2 (master mode), 4.3 (transmission formats), 4.4 (baud rate), 4.5 (special features), 4.6 (error conditions).
- **W25Q**: Winbond W25Q32JV data sheet, a flash memory: modes 0 and 3, instruction format, AC characteristics (tSLCH, tCHSL, tSHSL, tCLQV).
- **MCP3008**: Microchip MCP3004/3008 data sheet, an ADC read in modes 0,0 and 1,1, with words that are not 8 bits long on the wire.
- **ADXL345**: Analog Devices data sheet, a sensor in mode 3 with several bytes under one select.

A bin is a value or a range that a random session must have hit at least once. `x` between two names is a cross: every pair must be hit.

| No | Source | Requirement | Bins | Checked today |
|---|---|---|---|---|
| S1 | BG 4.3.1 | The clock rests at the level CPOL: before the select goes low, between words and after the select goes high | mode 0, 1, 2, 3 x clock level at select fall and at select rise | |
| S2 | BG 4.3.2 | CPHA = 0: the first data bit is on the wire before the first clock edge. Data is sampled on the first edge of each period and changes on the second | mode 0, 2 x time from data valid to the first edge, in half periods | |
| S3 | BG 4.3.3 | CPHA = 1: data changes on the first edge of each period and is sampled on the second. The last bit stays until the select goes high | mode 1, 3 x hold of the last bit after the last edge | |
| S4 | BG 4.3; W25Q tCLQV | The controller samples the input on the sampling edge. A device may answer up to its output delay after the other edge, and the README states the delay that is accepted at each rate | output delay of the device: 0, middle, limit x rate | |
| S5 | BG 3.1.1 LSBFE | The highest bit goes first, or the lowest one if so set, in both directions | first bit: highest, lowest | |
| S6 | BG 4.3 (8 bits); MCP3008 (other lengths) | A word has the length that was set, in both directions, and the bits of a short word are in the low bits for the host | word length: 8, 9 to 15, 16, 17 to 31, 32 x mode 0, 1, 2, 3 | |
| S7 | W25Q tSLCH, tCHSH, tSHSL; BG 4.3 | The select goes low a set time before the first clock edge, stays low during the whole transfer, goes high a set time after the last edge, and stays high a minimum time between two transfers | time select to first edge; time last edge to select; select high between transfers: shortest, short, long | |
| S8 | BG 4.3 | A transfer of n words of b bits has exactly n x b clock periods. No edge more, no edge less, no pulse shorter than half a period | words in a transfer: 1, 2, 3 to 16, more x word length | |
| S9 | BG 4.4 | The rate is the one that was set, and the clock is low and high for half a period each, within one clock of the chip | rate: highest, high, middle, low, lowest x clock of the chip: -100 ppm, 0, +100 ppm | |
| S10 | BG 4.2 | Each word sent brings one word received, in the same order. Nothing is lost, doubled or invented in either direction | data each way: zeros, ones, alternating, one bit, other | |
| S11 | W25Q 6.1; ADXL345 | The select can stay low over many words, with or without a pause of the clock between words. During a pause the clock keeps its rest level | pause between words under one select: none, short, long x mode | |
| S12 | W25Q 6.1 | A transfer can be ended after any whole word. Then the select goes high and the clock is at rest | end after word: 1, 2, middle, last | |
| S13 | BG 4.5.2 (several slaves) | With several devices, only one select is low at a time, and the other devices see a clock that is not for them | select line: first, second x neighbour on the bus: yes, no | |
| S14 | BG 4.2 | The input may float or have any level while no device is selected, and in the bits where the device does not drive. The controller does not depend on it | input level while not driven: 0, 1, changing | |
| S15 | BG 4.6.2 mode fault | Several controllers on one bus: a select input that goes low stops the controller | mode fault | |
| S16 | BG 4.5.3 bidirectional mode | One data wire for both directions | one data wire | |
| S17 | BG 4.3.1 | A change of mode or rate happens while the select is high. The clock goes to its new rest level before the next select, and a device sees no edge while it is selected | mode before x mode after (16 pairs) ; rate change between transfers | |
| S18 | W25Q 8.2 | A flash memory is used with whole instructions: identity, read, write enable, page program, erase, status, each under one select | instruction: identity, read, program, erase, status x data length: 1, 2 to 255, 256, more than a page | |
| S19 | W25Q 8.2.4 (busy bit) | After a program or an erase the driver waits for the busy bit, and gives an error if it never ends | busy time: none, short, long, never | |
| S20 | this chip (spec 3, `RUN`) | Stop and start of the program in the middle of a word: the select goes high, the clock goes to rest, the next transfer is good | `RUN` 0 then 1 x moment: at rest, in a word, between words | |
| S21 | BG 4.2 (SPTEF, SPIF) | A host that is slow to give the next word or to take the last one does not change the wire: the clock waits, or the error is reported. No bit is invented | host late to write: yes, no; host late to read: yes, no; buffer full at that moment | |
| S22 | BG 4.3.2 note | CPHA = 0 and several words under one select: the first bit of the next word is put on the wire at the last edge of the word before | mode 0, 2 x words under one select 2 or more | |
| S23 | this chip (README table) | The limits that the README states hold all at once: highest rate, each mode, longest word, clock error, busy neighbours | highest rate x mode x word length x neighbours on the bus | |
