# CAN: what the standard asks

Source: CAN Specification 2.0 of Bosch, parts A and B, with the numbers of the paragraphs of the print by Motorola (BCANPSV2), which has the
same text. Next to them, what ISO 11898-1 changes and is public: a receiver that sees a dominant last bit of the end of frame, the third bit of the
intermission, DLC over 8. The rows were written before the tests of `examples/can` were read, and committed before the last two columns were filled.
TEC and REC are the error counters for sending and receiving.

The transceiver (ISO 11898-2), its levels and its times are not here. Its delay is: it is a part of each bit.

The column **Checked before the sessions** says what the tests in `examples/can/protocol.py` did when this plan was written. `Sessions` is filled from the
coverage of `verif/random/can`.

## Frames

| # | Paragraph | Requirement | Bins | Checked before the sessions | Sessions |
|---|---|---|---|---|---|
| C-01 | 10.3.1.1 | A start of frame is one dominant bit, and only on a free bus. All synchronise on it | start after idle, right after the third bit of the intermission | busy_bus, joins_a_full_bus | |
| C-02 | 10.3.1.2 | Standard: 11 bits, RTR. Extended: 11 bits, SRR recessive, IDE recessive, 18 bits, RTR. Highest first | identifiers 0, all ones, one bit, random; both kinds; sent, received | both_directions, field_ends_stuffed | |
| C-03 | 10.3.1.2 | A receiver takes a dominant SRR in an extended frame | SRR 0, 1 | **no test** | |
| C-04 | 10.3.1.3 | Reserved bits are sent dominant, and accepted with any value | r0, r1 each 0, 1; standard and extended | **no test** of recessive reserved bits | |
| C-05 | 10.3.1.3 | DLC 0 to 8 is the number of bytes. ISO: 9 to 15 are 8 bytes | DLC 0 to 15 received; 0 to 8 sent | DLC 0 to 8. 9 to 15: **no test** | |
| C-06 | 10.3.1.4 | 0 to 8 bytes, highest bit first | data 00, FF, random | both_directions | |
| C-07 | 10.3.1.5 | CRC-15 with 4599 over SOF, arbitration, control and data without stuff bits. Recessive delimiter | all lengths, both directions | crc_ends | |
| C-08 | 10.3.1.6 | A receiver with a right CRC sends the ACK bit dominant, standard and extended, if it wants the message or not | ACK to frames that the filter takes, and to the others | all tests. README: no filters | |
| C-09 | 10.3.1.6, 11.1.3 | With a wrong CRC there is no ACK, and the error flag starts after the ACK delimiter | wrong CRC in each of its 15 bits | after_the_crc: lowest bit | |
| C-10 | 10.3.1.7 | End of frame: 7 recessive bits | each frame sent | checker EOF | |
| C-11 | 10.3.2 | A remote frame has RTR recessive and no data, whatever the DLC | DLC 0, 1 to 8, over 8; both directions | both_directions: DLC 4, 8 | |
| C-12 | 10.7 | After five equal bits goes one of the other value, from SOF to the end of the CRC. The stuff bit counts for the next five | stuff bit in ID, control, data, CRC; chains; both values; both directions | field_ends_stuffed, crc_ends | |
| C-13 | 10.7 | A stuff bit after the last bit of the CRC, before the delimiter | CRC that ends with 5 equal bits, value 0, 1; sent, received | crc_ends | |
| C-14 | 10.7 | CRC delimiter, ACK, end of frame, error and overload frames have no stuff bits | each | checker | |
| C-15 | 10.5 | Filter: what it takes reaches the user, the rest does not | takes, refuses | not supported: README, "No filters" | |
| C-16 | 10.6.1 | For the sender the message is good if there is no error until the last bit of the end of frame | dominant bit in each of the 7 bits | spoiled_end | |
| C-17 | 10.6.2 | For a receiver it is good until the last but one. A dominant last bit is no error but an overload, and the message is given | dominant in bits 1 to 6, in bit 7 | after_the_acknowledge, long_flags | |
| C-18 | 10.3.5.1 | Between frames there are 3 recessive bits, and nobody starts before | next frame after 3 bits, 4 to 10, later | arbitration, joins_a_full_bus | |
| C-19 | 10.3.5.1, 7.1 | A dominant third bit of the intermission is a start of frame. If we want to send, we go on with the identifier | start of the other at the third bit × we wait to send, or not | not as in the standard: `can.s`, README points to it. **No test** of what it does then | |
| C-20 | 10.3.5.3 | An error passive sender waits 8 bits more after the intermission. If another one starts, it receives | passive, with and without another sender in the 8 bits | nobody_listens. 8 bits also after a received frame: `can.s` | |
| C-21 | 10.3.4 | A dominant first or second bit of the intermission gives an overload frame: 6 dominant, 8 recessive, begun one bit later | bit 1, 2 | overload, long_flags | |
| C-22 | 10.3.4, 7.1 | A dominant last bit of an error or overload delimiter gives an overload frame, and the counters stay | delimiter of error, of overload | long_flags: in part | |
| C-23 | 10.3.4 | At most two overload frames delay the next frame; those of others are accepted | 1, 2, 3 in a row | overload: 1, 2 | |
| C-24 | 9.5, 10.3.2 | A remote frame does not give an answer alone unless the user says so | remote received | both_directions | |

## Arbitration

| # | Paragraph | Requirement | Bins | Checked before the sessions | Sessions |
|---|---|---|---|---|---|
| C-30 | 9.7, 10.3.1.2 | Recessive sent and dominant seen in the arbitration field: we lose, stop at once and go on as receiver of that frame | lost in each of the 11 bits, in RTR, SRR, IDE, in each of the 18 bits | arbitration_bits. SRR, IDE: arbitration | |
| C-31 | 9.7 | The winner goes on without damage | won against 1, 2, 3 nodes | arbitration_bits, busy_bus | |
| C-32 | 9.4 | Data wins over remote, standard wins over extended with the same 11 bits | each pair | arbitration | |
| C-33 | 10.3.5 | The loser tries again after the frame, and sends once | after one loss, several | arbitration | |
| C-34 | 10.6.2 | The frame that won is received and given whole by the loser | its ID, data against the scoreboard | arbitration_bits | |
| C-35 | 9.7 | Loss at a stuff bit: dominant seen in place of a recessive stuff bit is a stuff error, not a loss (see C-58) | stuff bit in the arbitration | spoiled_stuff_bits | |
| C-36 | 9.7 | Two nodes with the same identifier and other data: bit error in the data | same ID | **no test** | |

## Errors

| # | Paragraph | Requirement | Bins | Checked before the sessions | Sessions |
|---|---|---|---|---|---|
| C-40 | 11.1.1 | Bit error: a sender sees another value than it sent, outside of arbitration and ACK | dominant seen as recessive, the reverse; in control, data, CRC, delimiters, end of frame | disturbed, spoiled_end. Sent dominant, seen recessive: **no test** | |
| C-41 | 11.1.2 | Stuff error: the sixth equal bit, in SOF to CRC | six dominant, six recessive; in each field; receiver, sender | stuff_errors, spoiled_stuff_bits | |
| C-42 | 11.1.3 | CRC error: only for receivers | see C-09 | after_the_crc | |
| C-43 | 11.1.4 | Form error: dominant bit in the CRC delimiter, the ACK delimiter, the end of frame | each bit; receiver, sender | after_the_acknowledge, spoiled_end | |
| C-44 | 11.1.5 | ACK error: a sender sees no dominant ACK | alone on the bus | nobody_listens | |
| C-45 | 11.2 | The error flag starts at the bit after the error (for a CRC error after the ACK delimiter) | error kind × role × state; start measured; in each turn of the threads | stuff_errors, spoiled_*; four turns since a374039, for the sender only | |
| C-46 | 10.3.3.1, 12.1 | Active: 6 dominant bits. Passive: 6 recessive bits | active, passive × role | long_flags, passive_sender. Passive receiver: **no test** | |
| C-47 | 10.3.3.1 | A passive flag is complete after six equal bits, from when they begin | passive × others active, passive, silent | passive_sender: in part; `can.s` has a difference | |
| C-48 | 10.3.3.2 | After the flag: recessive until the bus is recessive, then 7 recessive bits more | flag of others longer by 0 to 6 bits | long_flags, after_long_flags | |
| C-49 | 11.2 | A dominant bit in the error delimiter (bits 2 to 7) is a form error: a new flag | each bit | disturbed: **in part** | |
| C-50 | 10.6, 9.9 | A damaged message is sent again alone, and it is given once by the receiver | 1, 2, more damages one after the other | busy_bus, disturbed | |

## Fault confinement

| # | Paragraph | Requirement | Bins | Checked before the sessions | Sessions |
|---|---|---|---|---|---|
| C-51 | 12.2 (1) | Receiver, error: REC +1, but not for a bit error in an active flag or overload flag | each kind | stuff_errors | |
| C-52 | 12.2 (2) | Receiver, dominant bit right after its flag: REC +8 | dominant after the flag, or not | long_flags | |
| C-53 | 12.2 (3) | Sender, error flag: TEC +8 | each kind | spoiled_end | |
| C-54 | 12.2 (3) exc. 1 | Passive sender, no ACK, and no dominant bit in its flag: TEC stays. A node alone never goes off the bus | alone for a long time; dominant in the flag | nobody_listens, passive_sender | |
| C-55 | 12.2 (4), (5) | Bit error in an active flag or overload flag: +8 | bit 1 to 6 of the flag recessive × role | not as in the standard: `can.s` | |
| C-56 | 12.2 (6) | 8 dominant bits after the flag, and each 8 more: +8 | 7, 8, 15, 16, 24 bits × active, passive flag × role | long_flags, active only | |
| C-57 | 12.2 (7), (8) | Good message: sender TEC -1, receiver REC -1, never under 0; over 127 to 119 to 127 | from 0, 1 to 127, over 127 | receive_counter, bus_off | |
| C-58 | 12.2 (3) exc. 2 | Stuff error in arbitration, recessive stuff bit seen dominant: TEC stays | once | spoiled_stuff_bits | |
| C-59 | 12.2 (9) | Passive from 128. The error that gets there still sends an active flag | TEC over the limit, REC over the limit | nobody_listens, bus_off | |
| C-60 | 12.2 (11) | Active again when both are under 128 | back by good frames | **no test** | |
| C-61 | 12.2 (10), 12.1 | Bus off from TEC 256: no influence on the bus, no ACK, no flag | frames of others while we are off | bus_off: no frame of others | |
| C-62 | 12.2 (12) | After 128 times 11 recessive bits the node may come back, with both counters 0 | bus free all the time; frames of others in the middle | bus_off, recovery_on_a_full_bus. The host has to ask | |
| C-63 | 12 | The user can see the state, the counters and each error | reads at any moment | all tests | |

## Bit timing

| # | Paragraph | Requirement | Bins | Checked before the sessions | Sessions |
|---|---|---|---|---|---|
| C-70 | 13.1, 13.8.1 | Bit time of 8 to 25 quanta, the sample point inside. Rates up to 1 Mbit/s | 1 Mbit/s, 500, 250, 125 kbit/s, lowest; sample point early, late | limits. **README does not give the sample point (75 %) or the jump (25 %)** | |
| C-71 | 13.9.1 | Hard synchronisation at the start of frame | phase of the outside: 16 parts of 4 clocks | both_ways | |
| C-72 | 13.9.4, 13.9.5 | Resynchronisation by at most SJW on edges from recessive to dominant, once in a bit | phase error under SJW, over SJW; early, late | limits, busy_bus | |
| C-73 | 13.9.5 (4) | A sender does not resynchronise on edges that are late because of its own delay | delay of the bus: 0, half, most | one test with the two pins, no delay: **no test** of a delay. README: silent | |
| C-74 | 13.9.5 (2) | An edge counts only if the last sample was different. A short pulse does not disturb | dominant pulse in the idle state, shorter than the sample point | **no test** of short pulses | |
| C-75 | 7.5, 7.1 | Clock tolerance: up to 1.58 %, as the settings allow | other end at -limit, 0, +limit; chip ±100 ppm | limits. README: ±6250 ppm | |
| C-76 | 13.4 | The segment for the delay covers twice the delay of the bus, also for the ACK and the arbitration | delay × arbitration, ACK | **no test**. README: silent | |

## Crosses

| # | Cross |
|---|---|
| CX-1 | error kind (bit, stuff, CRC, form, ACK) × field × role |
| CX-2 | error kind × role × state (active, passive) |
| CX-3 | role × state × what the others do in our flag (nothing, join, longer flag, silent) |
| CX-4 | turn of the thread and part of the clock (16 parts) × error kind |
| CX-5 | arbitration: bit where it was lost × frame kind of the winner |
| CX-6 | length of the delay × number of nodes |
| CX-7 | place of the disturbance in the frame (each bit from SOF to the intermission) × role |
| CX-8 | bus off: coming back × traffic of others |

## Driver

| # | Requirement | Bins | Checked before the sessions | Sessions |
|---|---|---|---|---|
| C-80 | Each message that the driver took is sent once, in order, or reported as failed | 1, several waiting, queue full | busy_bus: one at a time, the driver has no queue | |
| C-81 | Each good message on the bus is given once, in order; if there is no room that is said, and never half a message | host slow, ring full, host reads at that moment | unread_frames | |
| C-82 | Neighbours that use the bus of the cluster change nothing | 0 to 3 busy threads | neighbours | |
