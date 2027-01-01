# USB, low speed device: what the standard asks

Source: Universal Serial Bus Specification 2.0, chapters 7, 8 and 9. HID 1.11 only for what a keyboard has to answer.
The rows were written from the text of the standard before the tests of `examples/usb` were read, and committed before the last
two columns were filled. Bit time: 1/1.5 MHz = 666.7 ns. "Other end" is the host or a hub.

The electrical part of chapter 7 (levels, rise times, cable, pull-up, currents) is the work of the pads and of the board. It is not here.

## Wire, chapter 7

| # | Paragraph | Requirement | Bins |
|---|---|---|---|
| U-01 | 7.1.7.1, 7.1.7.4.1 | Idle (J) of a low speed device is D- high and D+ low. K is the opposite. A packet starts with the change from J to K | each packet kind received, sent |
| U-02 | 7.1.8 | NRZI: a 0 changes the level, a 1 keeps it | data bytes 00, FF, 55, AA, random, in both directions |
| U-03 | 7.1.9.1 | After six ones the sender puts a 0. It counts from the last bit of SYNC on. The receiver takes it out | stuff bit in PID+address, data, CRC; in both directions |
| U-04 | 7.1.9.1 | The stuff bit goes in also when the six ones are the last bits before EOP | last six bits of CRC16 all ones, received and sent; last bits of CRC5 |
| U-05 | 7.1.9.1, 8.7.1 | Seven ones in a received packet are an error. The packet is ignored: no answer, no change of state | bad stuffing in token, data, handshake |
| U-06 | 7.1.10, 8.2 | SYNC is KJKJKJKK. Our packets have all eight bits. A receiver may see some of the first bits damaged by hubs | SYNC whole; first bit of SYNC short or long |
| U-07 | 7.1.11 | Our data rate is 1.5 Mbit/s ±1.5 % | clock of the chip -100, 0, +100 ppm |
| U-08 | 7.1.11, 7.1.15.1 | We receive with the rate of the other end (±0.25 % of the host, ±1.5 % before the hub) | rate slow, nominal, fast |
| U-09 | 7.1.15.1, table 7-5 | We receive with jitter: 141 ns from one edge to the next, 184 ns for pairs | jitter none, half, full; each edge early and late in turn |
| U-10 | 7.1.13.1.1 | Our own jitter is at most 25 ns to the next edge and 10 ns for pairs | each packet sent is measured |
| U-11 | 7.1.13.2.1 | Our EOP has SE0 for 1.25 to 1.5 us, then J for one bit, then we let go | each packet sent is measured |
| U-12 | 7.1.13.2.1, 8.3 | We accept an EOP with SE0 from 670 ns to 1.5 us | EOP 670 to 800 ns, 800 to 1200, 1200 to 1400, 1400 to 1500 |
| U-13 | 7.1.14, 8.7.3 | A short SE0 at the crossing of D+ and D- (under 210 ns) is not an EOP | glitch of SE0 under 100 ns, 100 to 210 ns, in an edge of the data |
| U-14 | 7.1.18.1 | We wait at least 2 bit times after the EOP before we answer | turn-around of each answer, measured |
| U-15 | 7.1.18.1 | The answer starts at most 6.5 bit times after the EOP (7.5 with a fixed cable) | the same, in each state and with neighbours busy |
| U-16 | 7.1.18.1 | The other end may send its next packet 2 bit times after an EOP | pause of 2, 3 to 7, 8 to 17, more than 17 bits before each packet kind |
| U-17 | 7.1.19.1 | After our data we wait for the handshake at least 16 and at most 18 bit times. Later it does not count | ACK after 2 to 7, 8 to 16, 18 to 30 bits, never |
| U-18 | 7.1.7.5 | SE0 for more than 2.5 us may be a reset; 10 ms surely is one. After it the device has address 0 and no configuration | SE0 of 2.5 us to 10 ms, 10 ms; in each state of the device |
| U-19 | 7.1.7.5 | SE0 under 2.5 us is not a reset | SE0 of 1.5 to 2.4 us |
| U-20 | 7.1.7.5, 9.2.6.2 | 10 ms after the reset the device answers, and it does not go to sleep before | first SETUP right after the reset, and after a pause |
| U-21 | 7.1.7.5 | A reset counts at any moment: in a packet of the host, in our packet, between the packets of a transaction | reset in token, in data, in our answer, between the stages |
| U-22 | 7.1.7.6 | After 3 ms of idle the device begins to suspend; at 10 ms it is suspended | idle of 1 to 2.9 ms, 3 to 10 ms, more than 10 ms |
| U-23 | 7.1.7.6, 8.5.5 | The keep-alive (an EOP alone) once in 1 ms keeps the device awake. It is not a packet and not a reset | keep-alive between transactions, between stages, between IN and its ACK that is lost |
| U-24 | 7.1.7.6, 9.1.1.6 | Suspend does not lose address or configuration | suspend in each state, then a transfer |
| U-25 | 7.1.7.7 | Resume: the host drives K for 20 ms and ends with a low speed EOP. Then the device works again | resume of 20 ms or more, then a transfer |
| U-26 | 7.1.7.7, 9.2.5.2 | If the device can wake the host: only after it was enabled, after 5 ms of idle, K for 1 to 15 ms | remote wake-up: on, off |
| U-27 | 8.1 | The bits of a byte go out with the lowest first | data against the scoreboard |

## Packets and transactions, chapter 8

| # | Paragraph | Requirement | Bins |
|---|---|---|---|
| U-30 | 8.3.1 | The four check bits of a PID are the complement of the first four. Otherwise the packet is ignored | one wrong bit in each of the 8 places; in token, data, handshake |
| U-31 | 8.3.1, 8.4.6 | PIDs that are not for us (SOF, PRE, PING, SPLIT, DATA2, MDATA, NYET, NAK and STALL from the host) give no answer | each of the 16 PIDs in the idle state; in place of the data; in place of the ACK |
| U-32 | 8.3.2.1 | Only tokens with our address count. After a reset the address is 0 | own address, 0, another one, one bit different |
| U-33 | 8.3.2.2 | A token for an endpoint that we do not have is ignored | endpoint 0, 1, 2 to 15; IN, OUT, SETUP |
| U-34 | 8.3.5.1 | A token with a bad CRC5 is ignored | each bit of the token wrong |
| U-35 | 8.3.5.2, 8.6.3 | Data with a bad CRC16 get no handshake and change nothing | wrong bit in the data, in the CRC; in SETUP, OUT |
| U-36 | 8.4.1, 8.7.1 | A packet with a wrong length (token not of 3 bytes, bits that are not a whole byte) is ignored | token short, long; data without CRC; part of a byte |
| U-37 | 8.4.4, 8.5.3 | Low speed data have at most 8 bytes | data of 0, 1 to 7, 8, more than 8 bytes |
| U-38 | 8.4.5, 8.4.6.1 | To an IN the device answers with data, NAK or STALL. To a bad token, nothing | answer to IN × state of the endpoint |
| U-39 | 8.4.6.3 | To OUT data: ACK if taken, also if the toggle is the old one; STALL if halted; NAK if not ready; nothing if damaged | answer to OUT × toggle × damage |
| U-40 | 8.4.6.4, 8.5.3 | To a good SETUP the device always answers ACK, never NAK or STALL. Also if the last transfer was not finished, or ended with STALL | SETUP in each stage of a transfer, and after STALL |
| U-41 | 8.5.3 | The data of a SETUP are DATA0 and 8 bytes | SETUP with DATA1, with another length |
| U-42 | 8.5.3, 8.6.1 | After the SETUP the first data packet is DATA1, and then they take turns | control reads of 1, 2, 3 or more packets |
| U-43 | 8.5.3 | The status stage goes the other way, with DATA1 and no bytes | status IN, status OUT |
| U-44 | 8.5.3.1 | A status OUT gets ACK if the request went well | after a read |
| U-45 | 8.5.3.2 | The host may end the data stage early: an OUT before all data were read is the status | read cut after 0, 1, more packets |
| U-46 | 8.5.3.2 | The device sends no more than wLength. If it has less, the last packet is short, and if the data fill it exactly there is an empty one | wLength 0, less than one packet, multiple of 8, equal, larger than what there is |
| U-47 | 8.5.3.3 | If the ACK of the last data packet is lost, the host sends it again or starts the status. Both have to work | lost ACK × last, other packet × repeat, go on |
| U-48 | 8.5.3.4 | A request that is not supported gives STALL in the data or the status stage, until the next SETUP | STALL for IN and OUT, several times, then a SETUP |
| U-49 | 8.5.4, 8.6.2 | Interrupt IN: data or NAK. The toggle changes only with an ACK | NAK, data, toggle 0 and 1 |
| U-50 | 8.6.4 | If the ACK of our data is lost we send the same data with the same toggle | lost once, more times; on endpoint 0 and 1; then new data |
| U-51 | 8.6.3 | If the host repeats OUT data because our ACK was lost, we send ACK and do not take them twice | repeat of SETUP; of OUT |
| U-52 | 8.6.1, 9.1.1.5 | The toggle of the interrupt endpoint is DATA0 after SET_CONFIGURATION, and after CLEAR_FEATURE(HALT) | toggle before: 0, 1 |
| U-53 | 8.7.2 | After an error the device waits for the next packet; it does not hang | good transaction right after each error kind |
| U-54 | 8.7.4 | Loss of activity in a packet, or no EOP at all: the device works again with the next packet | packet cut in SYNC, PID, address, data, with idle and without EOP |
| U-55 | 8.4.5 | We never answer a handshake, and never an ACK that we did not wait for | ACK alone |

## Requests, chapter 9 and HID

| # | Paragraph | Requirement | Bins |
|---|---|---|---|
| U-60 | 9.1.1 | States: default, address, configured. Each one takes what it has to take | each request × each state |
| U-61 | 9.2.6.3, 9.4.6 | SET_ADDRESS counts after the status stage, not before. At most 2 ms later the new address is valid, and the old one is not | status with the old address; status lost; address 0, 1, 127, random; address set twice |
| U-62 | 9.4.3 | GET_DESCRIPTOR: device, configuration, strings if the device names them. Others: STALL | each type and index; those that do not exist; device qualifier |
| U-63 | 9.4.7, 9.4.2 | SET_CONFIGURATION with 0, with our number, and with another one (STALL). GET_CONFIGURATION says it | values 0, 1, other |
| U-64 | 9.4.5 | GET_STATUS of device, interface and endpoint. Those that do not exist: STALL | each recipient, good and bad index |
| U-65 | 9.4.1, 9.4.9 | SET and CLEAR_FEATURE(ENDPOINT_HALT) on the interrupt endpoint: IN gives STALL, then not any more, and GET_STATUS says it | halt, clear, toggle after it |
| U-66 | 9.4.10, 9.4.4 | GET_INTERFACE gives 0. SET_INTERFACE 0 is accepted or STALL; others STALL | each one |
| U-67 | 9.2.7 | A request that the device does not know gives STALL, and the next one works | vendor, reserved types, random bytes |
| U-68 | 9.2.6.4 | Status in 50 ms, first data in 500 ms. A request without data never has an endless NAK | time from SETUP to the end |
| U-69 | 9.6, HID 6.2.1 | Descriptors are well formed: lengths, total length, one interface, low speed packet size 8, interval 10 ms or more | read and parsed in each session |
| U-70 | HID 7.1.1 | GET_DESCRIPTOR(report), and HID descriptor at the interface | each, all lengths |
| U-71 | HID 7.2 | GET_REPORT is required. SET_REPORT, GET/SET_IDLE, GET/SET_PROTOCOL (a boot keyboard must have protocol) are answered or give STALL | each one |
| U-72 | HID 7.2.1 | A report on the interrupt endpoint is exactly what the host program gave, each one once, in order | reports 1, several at once, queue full, report changed while the last is being sent |
| U-73 | HID 7.2.2, appendix F.5 | SET_REPORT (LEDs) reaches the program of the computer next to the chip exactly once | values, repeat after a lost ACK |
| U-74 | 9.1.1.5 | Without a configuration the interrupt endpoint does not answer | IN to endpoint 1 in default, address |

## Crosses

| # | Cross |
|---|---|
| UX-1 | packet kind (SETUP, OUT, IN, DATA0, DATA1, ACK) × error (none, PID, CRC, stuffing, length, cut, EOP) |
| UX-2 | error × state of the device (default, address, configured) |
| UX-3 | error × stage of the transfer (none, setup, data, status) |
| UX-4 | lost handshake (ours, theirs) × stage × last or not |
| UX-5 | reset or suspend × stage of the transfer |
| UX-6 | pause before the packet × packet kind |
| UX-7 | phase of the outside (16 parts of the four turns of a thread, 4 clocks) × packet kind |
| UX-8 | request × state × answer |
