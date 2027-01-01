# SPI target (a sensor with registers): what the standard asks, and where it is checked

The rows were written from the documents below, before the tests of `examples/spi_target` were read. The last column was filled in later (see the history of this file).

Sources:

- **BG**: SPI Block Guide V03.06 (Motorola/Freescale S12SPIV3), sections 4.1 (slave mode) and 4.3 (transmission formats).
- **ADXL345**: Analog Devices data sheet, "SPI": first byte with read bit, several-bytes bit and address; tDELAY, tQUIET, tDIS, tCS,DIS, tSETUP, tHOLD, tSDO.
- **BME280**: Bosch data sheet, 6.3 "SPI interface": modes 0 and 3, first bit is read or write, address of 7 bits, several registers under one select.
- **MCP23S08**: Microchip data sheet: the output is high impedance while the select is high.

A bin is a value or a range that a random session must have hit at least once. `x` between two names is a cross: every pair must be hit.

| No | Source | Requirement | Bins | Checked today |
|---|---|---|---|---|
| T1 | BG 4.1; MCP23S08 | While the select is high the target ignores the clock and the data input, and does not drive its output | clock edges while not selected: none, some, a whole transfer for another device; output: released | |
| T2 | BG 4.1 | A falling select starts a transfer from its first bit, whatever was left from the transfer before | state left by the transfer before: whole, cut in a byte, cut in the first byte | |
| T3 | BG 4.1; ADXL345 | A select that rises in the middle of a byte ends the transfer. The bits of that byte are dropped: no register is written with part of a byte | select rises after bit 1 to 7 x of the byte: address, first data, later data x what comes next: a write, a read | |
| T4 | BME280 6.3; ADXL345 | The input is sampled on the rising clock edge and the output changes after the falling one. Mode 0 and mode 3 both work with no setting | mode: 0, 3 x read, write | |
| T5 | BG 4.3 | Modes 1 and 2 (sampling on the other edge) | mode 1, 2 | |
| T6 | ADXL345 tSDO; BME280 t_delay_SDO | After a falling clock edge the output is valid within a stated time, so that the controller reads it at the next rising edge, at the highest rate of the README | output delay measured, in part of half a period: under 1/2, 1/2 to 1, over x rate: low, middle, highest | |
| T7 | BG 4.3.2 | Mode 0: the first bit of the answer is valid before the first rising edge of the byte, also of the first byte after the address | time from the last address edge to the first data edge: shortest, long | |
| T8 | ADXL345; BME280 6.3 | The first byte gives read or write and the address. In a write the next byte goes to that register. In a read the next byte comes from it | read, write x address: first, last, other | |
| T9 | ADXL345 (MB bit); BME280 6.3.1, 6.3.2 | More bytes under the same select use the next addresses (or address and data pairs in a write, as the part says), and the README says what happens after the last register | length: 1, 2, 3 to 16, more x burst passes the last register: yes, no | |
| T10 | BME280 6.3 | A register is written when its whole byte has arrived, not before, and exactly once | host reads the register around the moment of the write: before, in the last bit, after | |
| T11 | BG 4.1 | A register that the host changes while the controller reads it comes out as a whole byte, old or new, never a mixture | host write x bit of the read in which it falls: before the byte, in the byte | |
| T12 | ADXL345 tCS,DIS | The select stays high for a minimum time between two transfers. A shorter high pulse is either seen as an end, or not seen, and the README says from which length it is seen. In both cases no wrong register is written | select high for: under the limit, at the limit, short, long x the transfer after it is: a write, a read | |
| T13 | ADXL345 tDELAY, tQUIET | The select falls a minimum time before the first clock edge, and rises a minimum time after the last one | select to first edge: at the limit, short, long; last edge to select: at the limit, short, long | |
| T14 | BG 4.3 | The clock may stop for any time in any place while the select is low. The transfer goes on after the pause | pause after bit: 0 to 7 x of byte: address, data x length of the pause: short, long | |
| T15 | BME280 6.3 | Clock rate from very slow to the highest of the README, with a clock that is not half low and half high | rate: lowest, low, middle, highest x high part of the clock: 35 %, 50 %, 65 % x phase of the outside against the clock and the turn of the thread | |
| T16 | BG 4.1 | A low pulse on the select without any clock edge does nothing | select low with no edge; then a good transfer | |
| T17 | BG 4.1 | A number of clock edges that is not a multiple of 8: the bits after the last whole byte are dropped (same as T3), and the output is released when the select rises | extra bits: 1 to 7 | |
| T18 | MCP23S08; BG 4.5.2 | Another device may drive the shared output wire while this target is not selected, and nobody fights on the wire | neighbour drives the output wire while we are not selected: yes | |
| T19 | this chip (host side) | The host sees every write of the controller: none lost, none twice, in order, also when the controller writes without a pause at the highest rate and the host reads slowly. If the host can lose one, it is told | writes without a pause: 1, 2, many x host: fast, slow, reads in that moment | |
| T20 | this chip (spec 3, `RUN`) | The program is loaded or started while the select is low and the clock runs: nothing is written until the next falling select | start while: at rest, select low and no clock, in a byte | |
| T21 | this chip (spec 3, `RUN`) | Stop and start of the program in the middle of a transfer: registers stay, the output is released or at rest, the next transfer is good | `RUN` 0 then 1 x moment: at rest, in the address, in the data | |
| T22 | ADXL345 (3-wire), daisy chain | One data wire for both directions, or a chain of targets | 3-wire, chain | |
| T23 | this chip (README table) | The limits that the README states hold all at once: highest rate, worst clock shape, clock error of the chip, busy neighbours | highest rate x worst clock shape x neighbours on the bus | |
