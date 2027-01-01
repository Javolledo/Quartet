# I2C, controller and target: what the standard asks, and where it is checked

The rows were written from the document below, before the tests of `examples/i2c` were read. The last column was filled in later (see the history of this file).

Source: **UM** = NXP UM10204, "I2C-bus specification and user manual", Rev. 7.0, October 2021. Paragraph numbers are its own. Times are those of Table 11 (Standard, Fast and Fast-mode Plus).

A bin is a value or a range that a random session must have hit at least once. `x` between two names is a cross: every pair must be hit. "Bit 1 to 9" counts the nine clock pulses of a byte, the ninth being the acknowledge.

## Both roles

| No | Source | Requirement | Bins | Checked today |
|---|---|---|---|---|
| B1 | UM 3.1.1 | SDA and SCL are only ever pulled low or released. No device drives a high level | every change to high is a release (rule of the checker) | |
| B2 | UM 3.1.3 | SDA changes only while SCL is low, except for START and STOP | every data edge (rule of the checker) x mode: 100, 400, 1000 kbit/s | |
| B3 | UM 3.1.5 | A byte has 8 bits, the highest first. A transfer has any number of bytes | data: zeros, ones, alternating, one bit, other | |
| B4 | UM 6.1 Table 11, tr | All times hold with the slowest rise that the mode allows (1000, 300, 120 ns) and with a fast one | rise time: fast, slowest of the mode x mode | |
| B5 | UM 6.1 Table 11, tSP | In Fast-mode and Fast-mode Plus a pulse shorter than 50 ns on SDA or SCL is ignored | spike on: SDA, SCL x level of SCL: low, high x our role: sending, receiving | |

## Controller

| No | Source | Requirement | Bins | Checked today |
|---|---|---|---|---|
| C1 | UM 3.1.4; Table 11 tHD;STA | START: SDA falls while SCL is high, and SCL falls not earlier than tHD;STA after it | mode x measured tHD;STA | |
| C2 | UM 3.1.4; Table 11 tSU;STO, tBUF | STOP: SDA rises while SCL is high, tSU;STO after SCL rose. The next START comes not earlier than tBUF after it | mode x pause to the next transfer: shortest, short, long | |
| C3 | UM 3.1.4; Table 11 tSU;STA | Repeated START: SDA is released, then SCL, then SDA falls tSU;STA later. No STOP in between | transfer with repeated START: write then read, read then write, write then write, read then read | |
| C4 | UM 6.1 Table 11, fSCL, tLOW, tHIGH | The clock is not faster than the mode allows, and is low and high for the minimum times, measured on the wire with the rise time of B4 | mode x rise time x clock of the chip: -100 ppm, 0, +100 ppm | |
| C5 | UM 6.1 Table 11, tSU;DAT, tHD;DAT | Data is put on SDA after SCL fell, and is stable tSU;DAT before SCL rises | mode x rise time (rule of the checker) | |
| C6 | UM 3.1.10 | The first byte is the address of 7 bits and the direction bit | address: lowest allowed, highest allowed, other x direction | |
| C7 | UM 3.1.6 | In the ninth clock the controller releases SDA and reads the acknowledge of the target | acknowledge, no acknowledge x of: the address, first data byte, a middle one, the last one | |
| C8 | UM 3.1.6 | After no acknowledge the controller sends a STOP (or a repeated START), tells the host which byte was refused, and the next transfer works | no acknowledge at: address, first data, middle, last x what comes next: write, read, same address, other address | |
| C9 | UM 3.1.6 | In a read the controller acknowledges every byte but the last one, and then sends the STOP | read length: 1, 2, 3 to 16, more | |
| C10 | UM 3.1.5 | A write of any length, also of no data byte at all (address only) | write length: 0, 1, 2, 3 to 16, more | |
| C11 | UM 3.1.9 | Clock stretching: after it releases SCL, the controller waits until SCL is really high before it counts the high time, in every one of the nine clocks | stretch in clock: 1 to 9 x length: under one bit, 1 to 10 bits, long x byte: address, data written, data read | |
| C12 | UM 3.1.9; SMBus 3.0 4.2.3 (for the number only) | A target that holds SCL low for ever: the driver gives up after a stated time, says so, and leaves the bus released | stretch without end x in: address, data | |
| C13 | UM 3.1.7 | Clock synchronisation with another controller: the low time is the longest of both, the high time the shortest | other controller: faster, slower, same rate | |
| C14 | UM 3.1.8 | Arbitration: a controller that sends a high bit and sees SDA low has lost. It stops driving at once, sends no STOP, and tells the host | lost at bit: 1 to 8 of the address, in a data byte, in the acknowledge of a read x the winner goes on: write, read | |
| C15 | UM 3.1.8 | After a lost arbitration the transfer can be tried again when the bus is free, and it works | tries until it works: 1, 2, more | |
| C16 | UM 3.1.4 | A controller does not start while the bus is busy: between a START and a STOP of another controller | bus at the request: free, busy with a transfer of another, STOP of another just seen | |
| C17 | UM 3.1.16 | SDA stuck low by a target: the controller sends up to nine clock pulses to free the bus, or the text says that it does not | SDA stuck low at the start x freed after: 1 to 9 clocks, never | |
| C18 | UM 3.1.16 | SCL stuck low at the start: the driver says so and does not hang | SCL low at the start | |
| C19 | UM 3.1.11 | Addresses of 10 bits: two bytes, `11110xx` first | 10-bit address: write, read (with repeated START) | |
| C20 | UM 3.1.12, 3.1.13 | General call, address 0 | general call sent | |
| C21 | UM 5.3, 3.2 | High-speed mode and Ultra Fast-mode | Hs, UFm | |
| C22 | UM 3.1.10 fig. 14; 24C02 data sheet | Memory driver: write of the word address and then data; read at the current address; read at a given address with a repeated START; a write crosses no page border; the driver waits for the write cycle by asking until the memory acknowledges | operation: byte write, page write, over a page border, current read, random read, sequential read over the end x write cycle: short, long, never ends | |
| C23 | this chip (spec 3, `RUN`) | Stop and start of the program in the middle of a transfer: both wires are released or the driver frees the bus, and the next transfer is good | `RUN` 0 then 1 x moment: at rest, in the address, in data, while stretched | |
| C24 | this chip (README table) | The rates of the README hold all at once with the slowest pull-ups, the clock error of the chip and busy neighbours | mode x slowest rise x neighbours on the bus | |

## Target

| No | Source | Requirement | Bins | Checked today |
|---|---|---|---|---|
| G1 | UM 3.1.10 | The target acknowledges its own address, in both directions | own address x read, write | |
| G2 | UM 3.1.10 | Another address: no acknowledge, SDA stays released for the whole transfer, and nothing is stored | other address: one bit away from ours (each of 7), far x the other transfer is: short, long, with our address as a data byte | |
| G3 | UM 3.1.6; Table 11 tVD;ACK | The acknowledge is on SDA within tVD;ACK after SCL fell, stays while SCL is high, and is released after the ninth clock | mode x measured tVD;ACK | |
| G4 | UM 3.1.6; Table 11 tVD;DAT, tHD;DAT | As a sender: each bit is on SDA within tVD;DAT after SCL fell, and stable while SCL is high | mode x rise time x measured tVD;DAT x phase of the outside against the clock and the turn of the thread | |
| G5 | UM 3.1.6 | As a sender: after no acknowledge of the controller the target releases SDA, so that the controller can send a STOP | controller refuses after byte: 1, 2, 3 to 16, more | |
| G6 | UM 3.1.6 | As a sender: after an acknowledge the next byte follows, for as long as the controller asks | read length: 1, 2, 3 to 16, more; read passes the last register | |
| G7 | UM 3.1.6 | As a receiver: each byte is acknowledged and stored, or refused with no acknowledge if it cannot be taken. Never acknowledged and lost | write length: 0, 1, 2, 3 to 16, more x host: idle, reads in that moment | |
| G8 | UM 3.1.10 note 4 | A START or repeated START in any place, also in the middle of a byte, resets the bus logic: the next byte is an address | START after bit: 1 to 9 x of byte: address, register number, data written, data read | |
| G9 | UM 3.1.4 | A STOP in any place ends the transfer. Part of a byte is dropped and not stored | STOP after bit: 1 to 9 x of byte: address, register number, data written, data read x what comes next: write, read | |
| G10 | UM 3.1.10 fig. 14 | Combined format: a write of the register number, a repeated START, and a read from that register | register: first, last, other x with repeated START, with STOP and START | |
| G11 | UM 3.1.9; Table 11 | The target holds SCL low only if the README says that it stretches, and then for no longer than stated. Without stretching it is fast enough at the highest rate of the README | our stretch measured: none, short, long x bit | |
| G12 | UM 6.1 Table 11 | The target follows a clock of any rate up to the one in the README, with the shortest low and high times of the mode, and with pauses of any length while SCL is low | rate: slow, 100, 400, highest x low time: shortest, long x pause in clock: 1 to 9 | |
| G13 | UM 6.1 Table 11, tSU;STA, tHD;STA, tSU;STO, tBUF | The target sees a START and a STOP made with the shortest times of the mode, and a START that comes tBUF after a STOP | STOP to START: shortest, long x mode | |
| G14 | UM 3.1.12, 3.1.13 | General call and the reserved addresses: answered or not, as the README says | address 0; `0000001`; `11110xx`; `11111xx` | |
| G15 | UM 3.1.11 | Address of 10 bits | 10-bit address | |
| G16 | UM 3.1.8 | The target never takes SDA low outside its acknowledge and its own data bits. So it cannot break the arbitration of two controllers that talk to others | transfers to others while we listen x our SDA: always released | |
| G17 | this chip (host side) | The host sees every byte that was written: none lost, none twice, in order. A register that the host changes while it is being read comes out whole | writes in a row: 1, 2, many x host reads: before, during, after | |
| G18 | this chip (spec 3, `RUN`) | The program is loaded or started in the middle of a transfer of others: it waits for the next START and drives nothing before | start while: bus free, in a transfer to another address, in a transfer to our address | |
| G19 | this chip (`target.s` and `target_unit.s`) | The two versions of the target, with and without a line unit, do the same on the wire up to the rate of each | version: thread only, with line unit x every row above | |
| G20 | this chip (README table) | The rates of the README hold all at once with the slowest pull-ups, the clock error of the chip and busy neighbours | highest rate of each version x slowest rise x neighbours on the bus | |
