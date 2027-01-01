; USB full speed, thread 1 of 3: listens. It knows whose turn it is and decides every answer before it is needed.
; usb_rx.v gives words of 16 bits: SYNC and PID, and then the bytes of the packet. A word lasts 20 instructions.
; An answer has to start 2 to 6.5 bits after the end of a packet. So the first word of every answer is ready beforehand.

.pin DP, uio0                   ; D+, high when idle
.pin DM, uio1

; ---- shared with the control thread, its PAIR.n. A bus reset copies them from INIT
.equ TOK0, 0                    ; token of endpoint 0 at the present address: address, endpoint and CRC5 together
.equ TOK1, 1                    ; endpoint 1, the data. A value that no token has, while there is no configuration
.equ TOK2, 2                    ; endpoint 2, notifications: never has any
.equ OUT0_HAND, 3               ; answer to the next data for endpoint 0. Endpoint 3 reads it as its token: never equal
.equ IN0_FIRST, 4               ; answer to the next IN of endpoint 0: SYNC and DATA0, DATA1, NAK or STALL
.equ IN1_FIRST, 5
.equ IN2_FIRST, 6
.equ IN1_STOP, 7                ; 0, or the STALL of a halted endpoint
.equ IN1_PID, 8                 ; SYNC and PID of the next data
.equ OUT1_HAND, 9               ; answer to data for endpoint 1 if there is room: ACK, or STALL if it is halted
.equ OUT1_ROOM, 10              ; buffers. If it is halted, more than there can be
.equ OUT1_PID, 11
.equ N_STATE, 12
.equ IN0_AT, 12                 ; data of the next IN of endpoint 0: address and bytes
.equ IN0_BYTES, 13
.equ OUT0_PID, 14               ; SYNC and PID that the data for endpoint 0 has to have
.equ OUT0_WORDS, 15             ; words of the last good packet for endpoint 0, with its CRC
; ---- two buffers in each direction. Who fills one adds 1 to WR and who empties it adds 1 to RD, without end
.equ IN_WR, 16                  ; host computer
.equ IN_RD, 17                  ; answer thread
.equ OUT_WR, 18                 ; this thread
.equ OUT_RD, 19                 ; host computer
.equ JOB, 20                    ; what the answer thread does next: an address of its program
.equ HAND, 21                   ; its answer if the data that comes is good
.equ BAD, 22                    ; damaged data packets
.equ OUT1_AT, 23                ; address of the buffer for the next data of endpoint 1
.equ INIT, 24
; ---- constants
.equ W_ACK, 40                  ; SYNC and PID
.equ W_IN, 41
.equ W_OUT, 42
.equ W_SETUP, 43
.equ W_DATA0, 44
.equ W_DATA1, 45
.equ W_NAK, 46
.equ FLIP, 47                   ; DATA0 <-> DATA1
.equ GOOD, 48                   ; CRC register after good data
.equ GOOD_LONG, 49              ; and after one more bit, when a hub has stretched the last one
.equ J_END, 50                  ; jobs
.equ J_ACKED, 51
.equ J_ARM, 52
.equ TXC_SYNC, 53
.equ J_SETUP, 54
.equ AT_CONTROL, 55             ; buffer for the next packet of endpoint 0. The last good one is in the other
.equ OUT_BUF, 95                ; 2 buffers, one every 64 words. 64 bytes and their CRC are 33 words, up to a multiple of 64
.equ OUT_END, 33                ; address after the last word received, from which the host computer finds the length
.equ OUT_STAT, 34               ; and STAT, with the bits of that word
.equ CONTROL_BUF, 208           ; 2 buffers for endpoint 0, or a damaged packet would write over a good one
.equ CONTROL_FLIP, 32           ; what changes between their addresses
.equ BUF_MASK, 63
.equ BUF_FLIP, 192              ; what changes between the addresses of both

.equ F_RXF, 2
.equ F_END, 8                   ; EV1
.equ STAT_LOW, 0x20             ; the level behind EV1: both lines are low
.equ K_SETUP, 0                 ; what the data are
.equ K_STATUS, 1                ; endpoint 0 after OUT
.equ K_DATA, 2
.equ T_RESET, 150               ; 2.5 us: both lines low for longer are a reset
; A packet that should have begun 16 to 18 bits after the last one is too late: 7.1.19.1. The program sees its PID, 16 bits
; later, and the instructions until `bdue` count too. So these numbers are measured:
.equ T_TURN, 151                ; data after a token: DATA0 17 bits, DATA1 15. No USB host needs more than 7.5
.equ T_ACK, 188                 ; the ACK of our data: 17 bits

; r4: whose data waits for the ACK of the USB host: 0 nobody, 1 endpoint 0, 2 endpoint 1. r5, r6: W_ACK, W_IN

reset:  ld    r5, [W_ACK]
        ld    r6, [W_IN]
        ldi   r4, 0
        signal PAIR0 | PAIR1    ; the control thread copies INIT
        waitp DP, 1
        teste LU.RXF | LU.EV1
        jmp   listen

low:    sync  r7                ; D+ low alone is also a damaged packet, or the USB host that wakes us up
        waitp DM, 1, to
        bnz   listen
        tstp  DP, 1
        bnz   listen
        jmp   reset

drop:   waite LU.RXF | LU.EV1, get
read:   ld    r0, LU.RXD        ; with a stretched bit it comes together with the end
skip:   tsti  r7, F_END         ; the rest of a packet that says nothing to us
        bz    drop
over:   ldi   r7, T_RESET
        sync  r7
        waitp DP, 1, to
        bz    low
listen: waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
first:  cmp   r0, r5            ; ACK is the first, because the next token can come at once
        bz    ack
        tsti  r7, F_RXF
        bz    skip
        cmp   r0, r6
        bz    in
        ld    r1, [W_OUT]
        cmp   r0, r1
        bz    out
        ld    r1, [W_SETUP]
        ldi   r4, 0             ; after any other packet, SOF too, an ACK is not for our data
        cmp   r0, r1
        bnz   skip

; ---- SETUP. Its data are always DATA0 and 8 bytes. If not, there is no answer: 8.5.3
        jal   r1, token
        ld    r1, [TOK0]
        cmp   r0, r1
        bnz   skip
        ld    r3, [W_NAK]       ; a new request: the old one is over
        st    r3, [IN0_FIRST]
        st    r3, [OUT0_HAND]
        ld    r3, [W_DATA1]     ; the stages that follow start with DATA1
        st    r3, [OUT0_PID]
        ld    r0, [J_SETUP]
        st    r0, [JOB]
        ld    r1, [AT_CONTROL]
        waite LU.RXF | LU.EV1, get
        ld    r3, LU.RXD
        ld    r0, [W_DATA0]
        cmp   r3, r0
        bnz   second            ; not there either, but then `instead` comes at its time
        bdue  wrong             ; too late
        ldi   r2, 4
four:   tsti  r7, F_END
        bnz   wrong
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        st    r0, [r1]
        addi  r1, 1
        djnz  r2, four          ; leaves K_SETUP
        signal FAR0             ; only now. The answer thread is ready after the end of 7 bytes, and before that of 8
        tsti  r7, F_END
        bnz   wrong
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        tsti  r7, F_RXF
        bz    wrong             ; 6 bytes
        teste LU.EV1
        bz    wrong             ; 9 or more: there are still 2 bits to spoil the CRC
        ldi   r7, F_END
        ld    r0, LU.RXD
        ld    r3, LU.STAT       ; the last word has 16 bits, or 1 that a hub made. After 7 bytes, 8 or 9
        swap  r3, r3
        addi  r3, 0x10
        tsti  r3, 0x80
        bz    end
wrong:  st    r0, LU.CRCL       ; with a wrong CRC the answer thread says nothing. An empty packet is short: do it soon
        jmp   skip

; ---- OUT: the answer to the data that comes next. From here on r1 is the address for the data
out:    ld    r3, [OUT1_HAND]   ; 7 instructions, or a stretched bit writes over the token before it is read
        ld    r4, [OUT_RD]
        ld    r0, [OUT_WR]
        sub   r4, r0
        ld    r0, [OUT1_ROOM]
        add   r4, r0
        jal   r1, token
        or    r4, r4
        bnz   room
        ld    r3, [W_NAK]       ; both buffers are full
room:   ldi   r4, 0
        ld    r1, [TOK1]
        ldi   r2, K_DATA
        cmp   r0, r1
        ld    r1, [OUT1_AT]
        bz    arm
        ld    r1, [TOK0]
        cmp   r0, r1
        bnz   skip
        ld    r3, [OUT0_HAND]
        ldi   r2, K_STATUS
        ld    r1, [AT_CONTROL]
arm:    st    r3, [HAND]
        ld    r0, [J_ARM]
        st    r0, [JOB]
        signal FAR0
        ld    r0, [W_DATA0]
        waite LU.RXF | LU.EV1, get
        ld    r3, LU.RXD
        cmp   r3, r0
        bz    take
        ld    r0, [W_DATA1]
second: cmp   r3, r0
        bz    take
        cmp   r3, r6            ; another packet instead of the data. If it is IN there is no time to begin again
        bz    instead
        st    r0, LU.CRCL       ; the answer thread can still be waiting for the data
        mov   r0, r3
        jmp   first
take:   bdue  wrong             ; too late
        ld    r0, [HAND]
        cmp   r0, r5
        bnz   skip              ; NAK or STALL: nobody wants the data
word:   waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        tsti  r7, F_END
        bnz   last
        st    r0, [r1]
        addi  r1, 1
        tsti  r1, BUF_MASK
        bnz   word
        teste LU.RXF | LU.EV1, get      ; 33 words: if the packet has not ended by now, it has more than 64 bytes,
        bz    wrong                     ; and there are 2 instructions left before the answer thread looks at the CRC
        ld    r0, LU.RXD
        tsti  r7, F_RXF
        bnz   count             ; a stretched bit. There is no room for it, but it counts as a word
last:   tsti  r7, F_RXF
        bz    end
        st    r0, [r1]
count:  addi  r1, 1
end:    ld    r0, LU.CRCH
        ld    r7, [GOOD]
        cmp   r0, r7
        bz    good
        ld    r7, [GOOD_LONG]
        cmp   r0, r7
        bnz   bad
        tstp  LU.LINE3, 1       ; this value is only good with one bit more than whole bytes
        bz    bad
good:   cmpi  r2, K_DATA        ; from here to `listen` there is just the time of our ACK and of the next PID
        bnz   other
        ld    r0, [OUT1_PID]
        cmp   r0, r3
        bnz   listen            ; again the last one: the USB host did not hear our ACK
        ld    r7, [FLIP]
        xor   r0, r7
        st    r0, [OUT1_PID]
        ld    r0, [OUT1_AT]
        st    r1, [r0+OUT_END]
        ld    r7, LU.STAT
        st    r7, [r0+OUT_STAT]
        ldi   r7, BUF_FLIP
        xor   r0, r7
        st    r0, [OUT1_AT]
        ld    r0, [OUT_WR]
        addi  r0, 1
        st    r0, [OUT_WR]
        notify 2
        jmp   listen            ; without a look for a reset: after our ACK it makes another EV1
other:  ld    r0, [AT_CONTROL]
        sub   r1, r0
        ldi   r7, CONTROL_FLIP
        xor   r0, r7
        st    r0, [AT_CONTROL]
        cmpi  r2, K_STATUS
        bz    status
        signal PAIR0            ; SETUP
        jmp   over
status: ld    r0, [OUT0_PID]
        cmp   r0, r3
        bnz   over              ; the wrong one, or again the last one: ACK and no more, 8.6
        st    r5, [OUT0_PID]    ; no request has a second packet
        st    r1, [OUT0_WORDS]
        signal PAIR1
        jmp   over
bad:    ld    r0, [BAD]
        addi  r0, 1
        st    r0, [BAD]
        jmp   over

; ---- r0: the 16 bits after the PID of a token. r7: the flags. Returns to r1
token:  waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        st    r0, LU.CRCL       ; seed for the data that comes, after the last bit of this packet
        mov   r2, r7
        ld    r7, LU.RXD        ; a stretched bit makes one more word
        teste LU.EV1, get
        or    r7, r2
        ld    r2, LU.STAT       ; still low: a reset came so soon that its EV1 is one with that of the token
        tsti  r2, STAT_LOW
        bnz   over
        ldi   r2, T_TURN
        sync  r2
        jr    r1

; ---- IN. The answers and the tokens of the endpoints are in the same order, and 9 bits after the PID it is known which one
in:     ldi   r4, 0
instead:
        ld    r1, [TXC_SYNC]    ; the answer thread can have prepared the unit for a handshake
        st    r1, LUX.TXC
        ld    r1, [J_END]
        st    r1, [JOB]
        ld    r0, LU.RXS        ; 52 clocks after the PID. Bit 8 needs 50, with one stuffed
        add   r0, r0
        swap  r0, r0
        andi  r0, 3
        own   r3, r0
        ld    r1, [r3+TOK0]
        ld    r3, [r3+IN0_FIRST]
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        cmp   r0, r1
        bnz   skip
        teste LU.RXF | LU.EV1, get
        bz    skip              ; longer than a token: the USB host is still sending
        st    r3, LUX.TXD       ; two instructions earlier it could be less than 2 bits after the token
        swap  r2, r3
        tsti  r2, 1             ; DATA0 and DATA1 are odd, NAK and STALL are not
        bz    hand
        tsti  r0, 0x80
        bnz   in1
        signal FAR1
        ldi   r4, 1
        jmp   sent
in1:    signal FAR0 | FAR1
        ldi   r4, 2
sent:   ld    r0, LU.RXD        ; a stretched bit of the token
        waitp LUX.LINE3, 1      ; our packet, from the first bit to the last
        waitp LUX.LINE3, 0
        ldi   r7, T_ACK
        sync  r7
        jmp   listen            ; without `over`, which needs the deadline too
hand:   signal FAR0
        jmp   read

ack:    or    r4, r4
        bz    skip
        teste LU.RXF | LU.EV1, get
        bz    skip              ; longer than an ACK: it does not count, 8.4.5
        bdue  read              ; too late
        djnz  r4, ack1
        ld    r0, [W_NAK]       ; until the control thread has the next part
        st    r0, [IN0_FIRST]
        signal PAIR1
        jmp   read
ack1:   ld    r0, [J_ACKED]
        st    r0, [JOB]
        signal FAR0
        notify 1
        ldi   r4, 0
        jmp   read
