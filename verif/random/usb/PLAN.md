# USB, low speed device: what the standard asks

Source: Universal Serial Bus Specification 2.0, chapters 7, 8 and 9. HID 1.11 only for what a keyboard has to answer.
The rows were written from the text of the standard before the tests of `examples/usb` were read, and committed before the last
two columns were filled. Bit time: 1/1.5 MHz = 666.7 ns. "Other end" is the host or a hub.

The electrical part of chapter 7 (levels, rise times, cable, pull-up, currents) is the work of the pads and of the board. It is not here.

The column **Checked before the sessions** says what the tests in `examples/usb/protocol.py` did when this plan was written. `Sessions` is filled from the
coverage of `verif/random/usb`.

## Wire, chapter 7

| # | Paragraph | Requirement | Bins | Checked before the sessions | Sessions |
|---|---|---|---|---|---|
| U-01 | 7.1.7.1, 7.1.7.4.1 | Idle (J) of a low speed device is D- high and D+ low. K is the opposite. A packet starts with the change from J to K | each packet kind received, sent | all tests (checker LINE) | `packet` kind, `answer` |
| U-02 | 7.1.8 | NRZI: a 0 changes the level, a 1 keeps it | data bytes 00, FF, 55, AA, random, in both directions | complete, chapter9 (fixed data) | scoreboard |
| U-03 | 7.1.9.1 | After six ones the sender puts a 0. It counts from the last bit of SYNC on. The receiver takes it out | stuff bit in PID+address, data, CRC; in both directions | chapter9, by chance (checker STUFF) | `stuff bits` where × from |
| U-04 | 7.1.9.1 | The stuff bit goes in also when the six ones are the last bits before EOP | last six bits of CRC16 all ones, received and sent; last bits of CRC5 | seventh_one for received data. Sent: by chance | `stuff bits` last bit of all |
| U-05 | 7.1.9.1, 8.7.1 | Seven ones in a received packet are an error. The packet is ignored: no answer, no change of state | bad stuffing in token, data, handshake | damaged (token, data), seventh_one. Handshake: **no test** | `packet` stuffing. USB-6 |
| U-06 | 7.1.10, 7.1.9.1 | SYNC is KJKJKJKK, and at low speed it comes whole: only at high speed a hub may drop bits of it. At the other end of the packet a hub can add one bit before the EOP | SYNC whole; extra bit before the EOP, also after six ones | SYNC in all tests. Extra bit: seventh_one | SYNC is always whole; `packet` one bit more. USB-4 |
| U-07 | 7.1.11 | Our data rate is 1.5 Mbit/s ±1.5 % | clock of the chip -100, 0, +100 ppm | limits (checker RATE) | checker, `settings` chip_ppm |
| U-08 | 7.1.11, 7.1.15.1 | We receive with the rate of the other end (±0.25 % of the host, ±1.5 % before the hub) | rate slow, nominal, fast | limits: host ±500 ppm with the chip ∓100 ppm and ±1.49 %. ±1.5 % at the host side: **no test**, README gives the sum for the clock of the chip | `settings` chip_ppm × host_ppm |
| U-09 | 7.1.15.1, tables 7-5, 7-9 | We receive with jitter: 75 ns from one edge to the next, 45 ns for pairs, besides the 1.5 % of our own clock (together 141 and 184 ns) | jitter none, half, full; each edge early and late in turn | **no test**. All tests have 0.3 ns or less. README: silent | `settings` jitter × chip_ppm |
| U-10 | 7.1.13.1.1 | Our own jitter is at most 25 ns to the next edge and 10 ns for pairs | each packet sent is measured | checker TXJ | checker |
| U-11 | 7.1.13.2.1 | Our EOP has SE0 for 1.25 to 1.5 us, then J for one bit, then we let go | each packet sent is measured | checker EOP, EOPT | checker of each packet |
| U-12 | 7.1.13.2.1, 8.3 | We accept an EOP with SE0 from 670 ns to 1.5 us | EOP 670 to 800 ns, 800 to 1200, 1200 to 1400, 1400 to 1500 | 1333 ns only. 670 to 1250 and 1500 ns: **no test** | `end of a packet` |
| U-13 | 7.1.14, 8.7.3 | A short SE0 at the crossing of D+ and D- (under 210 ns) is not an EOP | glitch of SE0 under 100 ns, 100 to 210 ns, in an edge of the data | damaged: in the idle state. In an edge of data: **no test** but skew of 0.1 ns | `both lines low in an edge`, with less time at the limits of the clock: `limits/usb` |
| U-14 | 7.1.18.1 | We wait at least 2 bit times after the EOP before we answer | turn-around of each answer, measured | checker TURN | `turn-around` |
| U-15 | 7.1.18.1 | The answer starts at most 6.5 bit times after the EOP (7.5 with a fixed cable) | the same, in each state and with neighbours busy | checker TURN, slow_chip. README: 4.1 to 5.1 bits | `turn-around`. USB-5 |
| U-16 | 7.1.18.1 | The other end may send its next packet 2 bit times after an EOP | pause of 2, 3 to 7, 8 to 17, more than 17 bits before each packet kind | 2 bits between token and data, 3 to 20 elsewhere | `packet` pause × kind |
| U-17 | 7.1.19.1 | After our data we wait for the handshake at least 16 and at most 18 bit times. Later it does not count | ACK after 2 to 7, 8 to 16, 18 to 30 bits, never | not supported: README, "Missing: the 18-bit limit". ACK after 3 bits only | `packet` pause; an ACK after 16 bits is open for the reference |
| U-18 | 7.1.7.5 | SE0 for more than 2.5 us may be a reset; 10 ms surely is one. After it the device has address 0 and no configuration | SE0 of 2.5 us to 10 ms, 10 ms; in each state of the device | resets (90 us), chapter9 (51 ms) | `both lines low` time × state |
| U-19 | 7.1.7.5 | SE0 under 2.5 us is not a reset | SE0 of 1.5 to 2.4 us | damaged: 400 ns. Near 2.5 us: **no test** | `both lines low` 1.5 to 2.4 us |
| U-20 | 7.1.7.5, 9.2.6.2 | 10 ms after the reset the device answers, and it does not go to sleep before | first SETUP right after the reset, and after a pause | resets, chapter9 | each session starts so |
| U-21 | 7.1.7.5 | A reset counts at any moment: in a packet of the host, in our packet, between the packets of a transaction | reset in token, in data, in our answer, between the stages | resets, 14 states | `both lines low` where × state, but not in our packet: both would drive the wires |
| U-22 | 7.1.7.6 | After 3 ms of idle the device begins to suspend; at 10 ms it is suspended | idle of 1 to 2.9 ms, 3 to 10 ms, more than 10 ms | suspend: 5 ms. The low current: README "Missing" | `idle` time × state |
| U-23 | 7.1.7.6, 8.5.5 | The keep-alive (an EOP alone) once in 1 ms keeps the device awake. It is not a packet and not a reset | keep-alive between transactions, between stages, between IN and its ACK that is lost | keep-alive in each test with frames, between transactions | keep-alives in each session |
| U-24 | 7.1.7.6, 9.1.1.6 | Suspend does not lose address or configuration | suspend in each state, then a transfer | suspend, configured only | `idle` × state, then traffic |
| U-25 | 7.1.7.7 | Resume: the host drives K for 20 ms and ends with a low speed EOP. Then the device works again | resume of 20 ms or more, then a transfer | suspend | `idle` resume |
| U-26 | 7.1.7.7, 9.2.5.2 | If the device can wake the host: only after it was enabled, after 5 ms of idle, K for 1 to 15 ms | remote wake-up: on, off | not supported: README, "Missing: remote wakeup" | no: the keyboard does not wake the host |
| U-27 | 8.1 | The bits of a byte go out with the lowest first | data against the scoreboard | all tests | scoreboard |

## Packets and transactions, chapter 8

| # | Paragraph | Requirement | Bins | Checked before the sessions | Sessions |
|---|---|---|---|---|---|
| U-30 | 8.3.1 | The four check bits of a PID are the complement of the first four. Otherwise the packet is ignored | one wrong bit in each of the 8 places; in token, data, handshake | damaged: bit 7 only | `bit that is wrong` PID, each bit |
| U-31 | 8.3.1, 8.4.6 | PIDs that are not for us (SOF, PRE, PING, SPLIT, DATA2, MDATA, NYET, NAK and STALL from the host) give no answer | each of the 16 PIDs in the idle state; in place of the data; in place of the ACK | **no test** of the PIDs that are not for us | `PID that is not for us` pid × when |
| U-32 | 8.3.2.1 | Only tokens with our address count. After a reset the address is 0 | own address, 0, another one, one bit different | chapter9 | `token` address |
| U-33 | 8.3.2.2 | A token for an endpoint that we do not have is ignored | endpoint 0, 1, 2 to 15; IN, OUT, SETUP | chapter9: endpoint 2 and IN only. OUT to endpoint 1: **no test** | `token` endpoint |
| U-34 | 8.3.5.1 | A token with a bad CRC5 is ignored | each bit of the token wrong | damaged: one bit | `bit that is wrong` token |
| U-35 | 8.3.5.2, 8.6.3 | Data with a bad CRC16 get no handshake and change nothing | wrong bit in the data, in the CRC; in SETUP, OUT | damaged: one bit, in SETUP | `bit that is wrong` data; `packet` CRC |
| U-36 | 8.4.1, 8.7.1 | A packet with a wrong length (token not of 3 bytes, bits that are not a whole byte) is ignored | token short, long; data without CRC; part of a byte | damaged, long_ack, setup_sizes | `packet` byte missing, byte more, part of a byte |
| U-37 | 8.4.4, 8.5.3 | Low speed data have at most 8 bytes | data of 0, 1 to 7, 8, more than 8 bytes | setup_sizes, damaged (40 bytes) | `packet` byte more, `PID that is not for us` |
| U-38 | 8.4.5, 8.4.6.1 | To an IN the device answers with data, NAK or STALL. To a bad token, nothing | answer to IN × state of the endpoint | complete, chapter9 | `answer` IN × stage × state |
| U-39 | 8.4.6.3 | To OUT data: ACK if taken, also if the toggle is the old one; STALL if halted; NAK if not ready; nothing if damaged | answer to OUT × toggle × damage | toggles. NAK to OUT: never needed | `answer` DATA0, DATA1 × stage |
| U-40 | 8.4.6.4, 8.5.3 | To a good SETUP the device always answers ACK, never NAK or STALL. Also if the last transfer was not finished, or ended with STALL | SETUP in each stage of a transfer, and after STALL | chapter9 (cut in the data stage), toggles | `transfer that is not finished` × another request |
| U-41 | 8.5.3 | The data of a SETUP are DATA0 and 8 bytes | SETUP with DATA1, with another length | setup_sizes, toggles | `answer` setup stage: refused when wrong |
| U-42 | 8.5.3, 8.6.1 | After the SETUP the first data packet is DATA1, and then they take turns | control reads of 1, 2, 3 or more packets | chapter9, toggles | `wLength` packets; toggle checked |
| U-43 | 8.5.3 | The status stage goes the other way, with DATA1 and no bytes | status IN, status OUT | chapter9, toggles | `request` taken |
| U-44 | 8.5.3.1 | A status OUT gets ACK if the request went well | after a read | chapter9 | `answer` status |
| U-45 | 8.5.3.2 | The host may end the data stage early: an OUT before all data were read is the status | read cut after 0, 1, more packets | chapter9: after one packet | `transfer that is not finished`, `wLength` |
| U-46 | 8.5.3.2 | The device sends no more than wLength. If it has less, the last packet is short, and if the data fill it exactly there is an empty one | wLength 0, less than one packet, multiple of 8, equal, larger than what there is | chapter9 | `wLength` against × full |
| U-47 | 8.5.3.3 | If the ACK of the last data packet is lost, the host sends it again or starts the status. Both have to work | lost ACK × last, other packet × repeat, go on | toggles: repeat. Go on without repeat: **no test** | `handshake that is lost` last in |
| U-48 | 8.5.3.4 | A request that is not supported gives STALL in the data or the status stage, until the next SETUP | STALL for IN and OUT, several times, then a SETUP | chapter9: one STALL each. Several: **no test** | `request` refused; repeated IN |
| U-49 | 8.5.4, 8.6.2 | Interrupt IN: data or NAK. The toggle changes only with an ACK | NAK, data, toggle 0 and 1 | complete, typing | `report` what × toggle |
| U-50 | 8.6.4 | If the ACK of our data is lost we send the same data with the same toggle | lost once, more times; on endpoint 0 and 1; then new data | toggles, damaged, idle_repeat | `handshake that is lost`, `report` again after a lost ACK |
| U-51 | 8.6.3 | If the host repeats OUT data because our ACK was lost, we send ACK and do not take them twice | repeat of SETUP; of OUT | toggles, lights_data | `handshake that is lost` device × setup, out |
| U-52 | 8.6.1, 9.1.1.5 | The toggle of the interrupt endpoint is DATA0 after SET_CONFIGURATION, and after CLEAR_FEATURE(HALT) | toggle before: 0, 1 | chapter9: toggle 1 before | toggle after SET_CONFIGURATION and CLEAR_FEATURE, scoreboard |
| U-53 | 8.7.2 | After an error the device waits for the next packet; it does not hang | good transaction right after each error kind | damaged | each session goes on after each error |
| U-54 | 8.7.4 | Loss of activity in a packet, or no EOP at all: the device works again with the next packet | packet cut in SYNC, PID, address, data, with idle and without EOP | damaged: one cut packet; resets | `packet` cut × stage. USB-3 |
| U-55 | 8.4.5 | We never answer a handshake, and never an ACK that we did not wait for | ACK alone | damaged | `packet` ACK × stage |

## Requests, chapter 9 and HID

| # | Paragraph | Requirement | Bins | Checked before the sessions | Sessions |
|---|---|---|---|---|---|
| U-60 | 9.1.1 | States: default, address, configured. Each one takes what it has to take | each request × each state | chapter9, for some requests | `request` name × state |
| U-61 | 9.2.6.3, 9.4.6 | SET_ADDRESS counts after the status stage, not before. At most 2 ms later the new address is valid, and the old one is not | status with the old address; status lost; address 0, 1, 127, random; address set twice | chapter9. Lost status: **no test** | `request` set address, `handshake that is lost` status |
| U-62 | 9.4.3 | GET_DESCRIPTOR: device, configuration, strings if the device names them. Others: STALL | each type and index; those that do not exist; device qualifier | chapter9 | `request` descriptors |
| U-63 | 9.4.7, 9.4.2 | SET_CONFIGURATION with 0, with our number, and with another one (STALL). GET_CONFIGURATION says it | values 0, 1, other | chapter9 | `request` set configuration 0, 1, other |
| U-64 | 9.4.5 | GET_STATUS of device, interface and endpoint. Those that do not exist: STALL | each recipient, good and bad index | chapter9; README for endpoint 0 with 0x80 | `request` get status, and of the endpoint |
| U-65 | 9.4.1, 9.4.9 | SET and CLEAR_FEATURE(ENDPOINT_HALT) on the interrupt endpoint: IN gives STALL, then not any more, and GET_STATUS says it | halt, clear, toggle after it | chapter9 | `request` halt, clear halt |
| U-66 | 9.4.10, 9.4.4 | GET_INTERFACE gives 0. SET_INTERFACE 0 is accepted or STALL; others STALL | each one | chapter9 | `request` get, set interface |
| U-67 | 9.2.7 | A request that the device does not know gives STALL, and the next one works | vendor, reserved types, random bytes | chapter9: 14 requests | `request` unknown |
| U-68 | 9.2.6.4 | Status in 50 ms, first data in 500 ms. A request without data never has an endless NAK | time from SETUP to the end | no NAK on endpoint 0 exists in the program | in each request |
| U-69 | 9.6, HID 6.2.1 | Descriptors are well formed: lengths, total length, one interface, low speed packet size 8, interval 10 ms or more | read and parsed in each session | complete: equal to what the driver made, which is **not an independent check** | data against what the reference makes alone |
| U-70 | HID 7.1.1 | GET_DESCRIPTOR(report), and HID descriptor at the interface | each, all lengths | complete, chapter9 | `request` HID and report descriptor |
| U-71 | HID 7.2 | GET_REPORT is required. SET_REPORT, GET/SET_IDLE, GET/SET_PROTOCOL (a boot keyboard must have protocol) are answered or give STALL | each one | chapter9, lights_data | `request` HID names |
| U-72 | HID 7.2.1 | A report on the interrupt endpoint is exactly what the host program gave, each one once, in order | reports 1, several at once, queue full, report changed while the last is being sent | typing, idle_repeat | `report` what; scoreboard |
| U-73 | HID 7.2.2, appendix F.5 | SET_REPORT (LEDs) reaches the program of the computer next to the chip exactly once | values, repeat after a lost ACK | lights_data, toggles | `request` set lights; the lights at the end |
| U-74 | 9.1.1.5 | Without a configuration the interrupt endpoint does not answer | IN to endpoint 1 in default, address | chapter9 | `answer` × state |

## Crosses

| # | Cross | Sessions |
|---|---|---|
| UX-1 | packet kind (SETUP, OUT, IN, DATA0, DATA1, ACK) × error (none, PID, CRC, stuffing, length, cut, EOP) | `packet` kind × damage |
| UX-2 | error × state of the device (default, address, configured) | `packet` damage × state |
| UX-3 | error × stage of the transfer (none, setup, data, status) | `packet` damage × stage |
| UX-4 | lost handshake (ours, theirs) × stage × last or not | `handshake that is lost` whose × stage |
| UX-5 | reset or suspend × stage of the transfer | `transfer that is not finished` stage × then |
| UX-6 | pause before the packet × packet kind | `packet` pause × kind |
| UX-7 | phase of the outside (16 parts of the four turns of a thread, 4 clocks) × packet kind | `packet` phase × kind |
| UX-8 | request × state × answer | `request` name × state, name × answer |
