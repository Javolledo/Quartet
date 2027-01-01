# UART: what the standard asks, and where it is checked

The rows were written from the documents below, before the tests of `examples/uart` were read. The last column was filled in later (see the history of this file).

Sources:

- **16550**: PC16550D data sheet (TI, SNLS378), section 8, registers LCR and LSR, and the receiver timing of section 8.
- **ST**: reference manual RM0090, chapter USART: frame, oversampling, tolerance of the receiver, break, idle.
- **232**: the usual asynchronous frame as TIA-232-F and ITU-T V.4 describe it: mark at rest, start, data from the lowest bit, parity, stop.

A bin is a value or a range that a random session must have hit at least once. `x` between two names is a cross: every pair must be hit.

| No | Source | Requirement | Bins | Checked today |
|---|---|---|---|---|
| U1 | 232; 16550 8.4 | The line is high at rest: before the first frame, between frames and after the last one | level at load; level after each frame; gap length (see U16) | |
| U2 | 232 | A frame begins with one start bit, low for one bit time | start width measured: in tolerance | |
| U3 | 232; 16550 8.4 | Data bits follow the start bit, lowest bit first | data: 0x00, all ones, 0x55, 0xAA, one bit set, one bit clear, other | |
| U4 | 16550 LCR[1:0] | A word has 5, 6, 7 or 8 bits | bits: 5, 6, 7, 8 | |
| U5 | 16550 LCR[3:5] | Parity is none, even, odd, or a fixed bit (mark, space). It comes after the highest data bit | parity: none, even, odd, mark, space x parity bit on the wire 0, 1 | |
| U6 | 16550 LCR[2] | The sender ends a frame with 1 or 2 stop bits (1.5 with 5 data bits), high | stop: 1, 2 x measured stop width | |
| U7 | 16550 LCR[2] note | The receiver checks the first stop bit only, whatever the setting. A sender with one stop bit is accepted by a receiver set to two | our stop setting 2 x sender stop 1 | |
| U8 | 232; ST "baud rate" | Every edge of the sender is at a whole number of bit times from the start edge, within the tolerance that the text of the part promises | rate: lowest, low, middle, high, highest x clock of the chip: -100 ppm, 0, +100 ppm | |
| U9 | 16550 8.4 (16x clock); ST "tolerance of the receiver" | The receiver samples each bit near its middle. It accepts a sender whose clock is off, up to a stated limit, with frames back to back | rate x sender clock error: -limit, negative, 0, positive, +limit x phase of the outside against the clock and the turn of the thread | |
| U10 | 16550 8.4 | A low pulse shorter than half a bit is not a start bit: the receiver looks again at the middle of the start bit and drops it | glitch width: under 1/4 bit, 1/4 to 1/2 bit x where: at rest, in the stop bit, just before a real start | |
| U11 | 16550 LSR[3] | A low stop bit is a framing error. It is reported for that character and for no other. The receiver then finds the next frame by itself | framing error x position in a burst: first, middle, last x what comes next: rest, a frame at once, a break | |
| U12 | 16550 LSR[2] | A wrong parity bit is a parity error, reported for that character and for no other. The data bits are still given | parity error x position: first, middle, last x what comes next: rest, a frame at once, another error | |
| U13 | 16550 LSR[4] | A line that stays low for a whole frame or more is a break. It is reported once, not as a stream of zero characters. Reception starts again only after the line went high and a new start bit came | break length: one frame, 1 to 2 frames, long x what comes next: a frame after 1 bit of rest, long rest | |
| U14 | 16550 LCR[6] | The sender can hold the line low to send a break, and the line returns high after it | break sent: length short, long; a frame after it | |
| U15 | 16550 LSR[1] | If the receive buffer is full, the new character is lost and an overrun is reported. The characters already stored are not changed, and their order is kept | fill of the buffer when a frame ends: empty, middle, one free, full x host reads in that moment: yes, no | |
| U16 | 232 | The start bit of the next frame may follow the stop bit at once. Any longer rest is also allowed | gap between frames: 0, under 1 bit, 1 to 10 bits, long | |
| U17 | 16550 8.1 (THR, FIFO) | Characters leave in the order in which the host wrote them. None is lost, sent twice or invented. A write to a full buffer is refused or reported | length of a send burst: 1, 2, up to the buffer, more than the buffer x pause of the host between writes: none, short, long | |
| U18 | 232 (two circuits) | Both directions are independent: a frame may arrive in any bit of a frame that is being sent | bit of the sent frame in which the received start edge falls: each bit, and rest | |
| U19 | 16550 8.4; ST | After the middle of the stop bit the receiver looks for a new start. So a sender that is faster, or whose stop bit is short, is still read | stop bit seen by the receiver: under 1 bit (fast sender), exact, long | |
| U20 | 232 (RTS, CTS); TL16C750 auto flow | Flow control by the lines RTS and CTS | rts/cts used | |
| U21 | 16550 (character time-out); ST "idle line" | A rest of the line after data can be reported to the host | silence reported | |
| U22 | 16550 LSR[5], LSR[6] | The host can know when everything has left the wire, not only the buffer | host asks "all sent" x moment: while sending, in the stop bit, after | |
| U23 | 16550 LCR, DLL/DLM | Rate and format can be changed between two transfers. The new values hold for the next frame, and no character appears on either side because of the change | change between transfers: rate, format, both, program loaded again x line at that moment: at rest, a frame arriving | |
| U24 | ST "receiver"; 16550 8.4 | A receiver that is switched on while the line is low, in the middle of a frame, must not give a good character made of half a frame without an error, or the text must say so | receiver starts while the line is: at rest, in a frame, in a break | |
| U25 | ST "tolerance of the receiver" | The receiver accepts edges that move around their ideal place (jitter) up to a stated limit | jitter of the sender: none, small, at the limit x rate | |
| U26 | ST "noise error" | Three samples around the middle of the bit, and a noise flag if they differ | noise flag | |
| U27 | ST TXINV/RXINV; 232 levels | Inverted lines, and the voltages of RS-232 | inverted | |
| U28 | ST "multiprocessor"; 16550 stick parity | Words of 9 bits, with an address mark | 9 bits | |
| U29 | this chip (spec 3, `RUN`) | Stop and start of the program in the middle of a frame: settings stay, the next frame is good, and a half frame is not given as good | `RUN` 0 then 1 x moment: at rest, while sending, while receiving | |
| U30 | this chip (README table) | The limits that the README states hold all at once: highest rate, both directions without a pause, clock error at both ends, busy neighbours | highest rate x both directions x worst clock error x neighbours on the bus | |
