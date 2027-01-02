# PS/2, host and keyboard: what the texts ask

There is no standard of a committee. The rows were written from two public texts, before reading the programs, the drivers, the device models or their tests:

- **IBM** = PC AT Technical Reference, March 1986, section 4, keyboard: "Clock and Data Signals", "Data Stream", "Keyboard Data Output", "Keyboard Data Input", "Commands from the System".
- **CH** = A. Chapweske, "PS/2 Mouse/Keyboard Protocol", 1999, by its sections.

Where they do not agree both limits are written. "Device" is the keyboard.

## Both ends

| N | Paragraph | Requirement | Bins that show it |
|---|---|---|---|
| P1 | IBM Data Stream | 11 bits: start 0, eight data bits with the lowest first, odd parity, stop 1 | `byte` all 256 in each direction, `parity_bit` 0, 1 |
| P2 | IBM Clock and Data | Both lines are open collector. Nobody drives them high | checker, in both programs |
| P3 | CH General | The device makes the clock: 10 to 16.7 kHz, 30 to 50 us in each half | `kbd_rate` 10, middle, 16.7 kHz × `duty` 30/50, equal, 50/30 |
| P4 | CH Device-to-Host | Data changes while the clock is high, 5 us or more after it rises, and 5 to 25 us before it falls | checker of the keyboard. `data_setup` 5, middle, 25 us for the host |
| P5 | IBM Commands | A command gets an answer in 20 ms at most | `answer_delay` fast, 1 ms, near 20 ms, none |
| P6 | this chip | Phase, neighbours and reads of the host change nothing | `phase` 4 turns × role × direction |

## The chip is the host

| N | Paragraph | Requirement | Bins that show it |
|---|---|---|---|
| H1 | IBM Data Output | Each frame of the keyboard arrives once and in order, also several without a pause | `frames_in_row` 1, 2, 3 to 8, more. `gap` |
| H2 | IBM Data Stream | A wrong parity is told. The byte is not given as good | `rx_error` parity × place in a row |
| H3 | IBM Data Stream | A stop bit at 0 is a frame error and is told, and so is a start bit at 1 | `rx_error` stop, start |
| H4 | CH Device-to-Host | A keyboard that stops in the middle of a frame does not hang the host. The next frame is right | `cut_after` each of 1 to 10 falling edges |
| H5 | IBM Data Output, CH | The host may hold the clock low at any time, 100 us or more (IBM: 60). Before the 10th edge (CH: 11th) the keyboard gives up that byte and sends it again | `inhibit_at` idle, each of the bits 1 to 11 × `inhibit_len` shortest, long |
| H6 | IBM Data Output | If the inhibit comes at or after the 10th edge (IBM) the frame is complete, and the host has to take it. It comes neither twice nor never | `inhibit_at` 10, 11, just after |
| H7 | IBM Data Input, CH | To send: clock low for more than 60 us (IBM) or 100 us (CH), data low, clock released | checker, `send_from` idle, in a frame that arrives |
| H8 | CH Host-to-Device | The host changes data only while the clock is low. The device reads at the rising edge | checker × `kbd_rate` |
| H9 | IBM Data Input | After the stop bit the host lets data go, and sees the acknowledge: data low in the 11th clock | `ack` yes, no |
| H10 | CH | The keyboard starts its clock in 15 ms at most, and the frame takes 2 ms at most. Otherwise an error is told | `start_delay` fast, middle, near 15 ms, never. `kbd_stops_at` each bit of the frame that it takes |
| H11 | IBM Data Input | If the host decides to send while a frame arrives: before the 10th clock it overrides it, later it receives it first | `collision_at` each of the bits 1 to 11, and the start bit in the same moment |
| H12 | IBM Data Input | An answer with a bad parity, or FE, makes the system send again. The two bytes of ED, F0 and F3 go together | `resend` FE, bad parity × first byte, second byte. Or left to the user by the README |
| H13 | IBM Commands | ED, EE, F0, F2, F3, F4, F5, F6, FE, FF with their answers: FA, EE, AB 83, AA | `command` each one |
| H14 | IBM Keyboard Scan Codes | Set 2: make, break with F0, prefix E0, and the E1 sequence of Pause. Sets 1 and 3 if they are promised | `code` plain, F0, E0, E0 F0, E1, or raw bytes |
| H15 | IBM Data Output | After a frame the system can hold the clock until it has processed it | `hold_after_frame` no, yes |
| H16 | this chip | A full ring loses whole bytes and tells it | `ring` empty, half, full |

## The chip is the keyboard

| N | Paragraph | Requirement | Bins that show it |
|---|---|---|---|
| K1 | IBM Data Output | It sends only if clock and data are high. CH: clock high for 50 us before | `start_when` idle, clock low, data low. Checker of 50 us |
| K2 | IBM Data Output, CH | The host lowers the clock before the 10th edge: the keyboard lets go of both lines, and sends the byte again later. CH: the whole chunk again | `inhibited_at` each of the bits 1 to 11, in each half of the clock |
| K3 | IBM Data Output | From the 10th clock on the frame is completed, and is not sent again | `inhibited_at` 10, 11 |
| K4 | IBM Data Output | It looks at the clock line while it is high, often enough to see 100 us of inhibit (IBM writes 60 ms in this text, CH no number) | `inhibit_len` 60, 100, 200 us, 1 ms |
| K5 | IBM Data Input | It looks for a request to send every 10 ms at most, and starts the clock in 15 ms at most (CH) | checker, `rts_when` idle, in its own frame, in the gap of two bytes |
| K6 | IBM Data Input | It reads 8 bits, parity and stop, and pulls data low in the 11th clock | `rx` good × `byte` |
| K7 | CH General | Wrong parity from the host: the answer is FE | `host_error` parity |
| K8 | IBM Data Input | Data low in the place of the stop bit: it goes on with the clock until data is high, then low for the acknowledge, and FE | `host_error` stop × `low_for` 1, 2, many clocks |
| K9 | CH Host-to-Device | The host gives up in the middle, with the clock low for 100 us. The keyboard forgets the byte | `host_abort_at` each of the bits 1 to 10 |
| K10 | IBM Commands | The answer comes in 20 ms, also if it was sending a key | `answer_while` idle, key waiting, in the middle of a break code |
| K11 | IBM Commands | FF: FA, then AA. F2: FA AB 83. EE: EE. ED, F0, F3: FA, the value, FA. FE: the last byte again. F4, F5, F6: FA. An unknown one: FE | `command` each one × after a resend |
| K12 | IBM Keyboard Data Output | Keys that come while the host inhibits wait in a buffer of 16 bytes, in order. If it overflows, 00 or FF takes the last place | `buffer` empty, some, full |
| K13 | IBM Data Output | Nothing lost, nothing twice, in any mixture of keys, commands and inhibits | scoreboard |
| K14 | CH Device-to-Host | Its clock is 10 to 16.7 kHz with every clock of the chip and every setting that is promised | checker × `rate` |
| K15 | both | Both ends start in the same moment: the host lowers the clock in the microseconds around the start bit | `collision` −5 to +5 us around the first edge |

Crosses: `inhibit_at` × `kbd_rate`. `cut_after` × `next`. `collision_at` × `phase`. `command` × `host_error`. `inhibited_at` × half of the clock × `phase`.

## Where it is checked today

Filled in after the rows were committed, from `examples/ps2/protocol.py` and its checker in `verif/devices/ps2`. "Rule" is a rule of the checker.

| N | Before the random sessions | Gap |
|---|---|---|
| P1 | Rules PS2-START, -PARITY, -STOP. `host_full_ring` has 70 codes | Not all bytes |
| P2 | The pin matrix (mode open drain). No rule looks at it: "who holds a wire" is not seen | |
| P3 | `host_limits`, `fastest`. Rules PS2-CLK-LO, -HI | |
| P4 | Rules PS2-SETUP, -HOLD. `host_limits` | |
| P5 | Rule PS2-REPLY | The answer near 20 ms, for the host |
| P6 | `neighbours`, one phase | The phases |
| H1 | `host_of_a_keyboard`, `host_full_ring` | |
| H2, H3 | `host_bad_neighbour`, one of each, alone | Inside a row of good ones |
| H4 | **No test** of a keyboard that stops. `host_bad_neighbour` holds the clock low in one place | Each bit |
| H5, H6 | The driver has no call to inhibit. The program does it with a full ring, in a broken frame and before a command. The README does not say that there is no call | |
| H7 | Rule PS2-INHIBIT, `wrong_constant` | Sending in the middle of a frame that arrives |
| H8 | Rule PS2-STABLE | |
| H9 | `host_bad_neighbour` | |
| H10 | `host_bad_neighbour`: no keyboard | A keyboard that starts late, or stops in the middle of our byte |
| H11 | **No test** | |
| H12 | `led_retry`, second byte | First byte |
| H13 | ED, F4, FF, EE | F2 with its three bytes |
| H14 | Raw bytes: the README gives codes, not keys | |
| H15 | Only with a full ring | |
| H16 | `host_full_ring`, `host_sends_with_a_full_ring`: nothing is lost, the keyboard keeps its codes | |
| K1 | Rule PS2-GAP | |
| K2 | `keyboard_bad_neighbour`, one place, with 500 us | Each bit, each half of the clock, shorter ones |
| K3 | **No test** | |
| K4 | `keyboard_limits` with 61 us before a command | |
| K5 | Rules PS2-CLK-HI, PS2-REPLY. `keyboard_commands` | A request in the middle of its own frame |
| K6 | `be_the_keyboard`, `keyboard_commands` | |
| K7, K8 | `keyboard_bad_neighbour` | |
| K9 | **No test** | |
| K10 | `keyboard_output_buffer` | |
| K11 | `keyboard_commands`, `resend_after_resend`. AA after FF is left to the user, and the README says so | |
| K12 | `type` waits for room in a buffer of 64, so nothing overflows | The README does not say that 00 or FF never comes |
| K13 | Parts | |
| K14 | Rules PS2-CLK-LO, -HI | |
| K15 | **No test** | |
