; Full duplex UART. The line unit moves the bits. This thread only keeps two rings in its page, so that the host
; computer can be late: the host builds the frames and checks them, which leaves the loop short. With a byte each way a
; turn is 25 instructions, 100 clocks, and the shortest frame at 5 Mbaud, 9 bits, takes 108.
.equ TX_HEAD, 0         ; host: frames put in the transmit ring
.equ TX_TAIL, 1         ; thread: frames taken from it
.equ RX_HEAD, 2         ; thread: frames put in the receive ring
.equ RX_TAIL, 3         ; host: frames taken from it
.equ LOST, 4            ; thread: frames dropped because the receive ring was full
.equ MARK, 5            ; thread: 0 after a load, and the mark below after the first start
.equ TX_RING, 64
.equ TX_SIZE, 64
.equ RX_RING, 128
.equ RX_SIZE, 128
.equ AFTER_LOSS_HIGH, 0x80      ; bit 15 of a received frame: some may be missing before it

; r3 RX_SIZE, which is also the bit that RX_RING sets in an address, r4 taken from the transmit ring, r5 put in the
; receive ring, r6 value of r5 at which that ring is full, r7 mark for the next received frame
        ldi r3, RX_SIZE
        ld r4, [TX_TAIL]        ; 0 after a load: a thread that is started again goes on where it was
        ld r5, [RX_HEAD]
        mov r6, r5              ; full as far as it knows: the first byte makes it look
        ld r7, [MARK]           ; a stop can come between the read of a frame, which is the only one, and its place in the ring
        ldi r1, 0
        ldih r1, AFTER_LOSS_HIGH
        st r1, [MARK]

loop:   teste LU.RXF            ;! old LU.RXF: unread frame arrived while stopped must be delivered with lost mark
        bz send
        ld r1, LU.RXD
        cmp r5, r6
        bnz keep
        ld r6, [RX_TAIL]        ; only now: the host may have made room
        add r6, r3
        cmp r5, r6
        bz full
        or r1, r7               ; the first frame that is kept after a loss always comes this way
        ldi r7, 0
keep:   own r2, r5              ; the page of the thread and the low byte of the count,
        or r2, r3               ; of which this makes the place in the ring
        st r1, [r2]
        addi r5, 1
        st r5, [RX_HEAD]

send:   ld r1, LU.STAT
        tsti r1, 2              ; the transmit buffer is full
        bnz loop
        ld r1, [TX_HEAD]
        cmp r1, r4
        bz loop
        mov r1, r4
        andi r1, TX_SIZE-1
        addi r1, TX_RING
        own r1, r1
        ld r2, [r1]
        addi r4, 1
        st r4, [TX_TAIL]        ; before the frame: after a stop here it is missing, and in the other order it would come twice
        st r2, LU.TXD
        jmp loop

full:   ld r2, [LOST]
        addi r2, 1
        st r2, [LOST]
        ldih r7, AFTER_LOSS_HIGH
        jmp send
