; Full duplex UART. The line unit moves the bits. This thread only keeps two rings in its page, so that the host
; computer can be late: the host builds the frames and checks them, which leaves the loop short enough for 3 Mbaud.
.equ TX_HEAD, 0         ; host: frames put in the transmit ring
.equ TX_TAIL, 1         ; thread: frames taken from it
.equ RX_HEAD, 2         ; thread: frames put in the receive ring
.equ RX_TAIL, 3         ; host: frames taken from it
.equ LOST, 4            ; thread: frames dropped because the receive ring was full
.equ TX_RING, 64
.equ TX_SIZE, 64
.equ RX_RING, 128
.equ RX_SIZE, 128
.equ AFTER_LOSS_HIGH, 0x80      ; bit 15 of a received frame: some were dropped before it

; r4 taken from the transmit ring, r5 put in the receive ring, r6 value of r5 at which that ring is full,
; r7 mark for the next received frame
        ldi r4, 0
        ldi r5, 0
        ldi r6, RX_SIZE
        ldi r7, 0

loop:   teste LU.RXF
        bz send
        ld r1, LU.RXD
        cmp r5, r6
        bz full
keep:   or r1, r7
        ldi r7, 0
        mov r2, r5
        andi r2, RX_SIZE-1
        addi r2, -RX_RING       ; own takes the low byte, which is now RX_RING + index
        own r2, r2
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
        st r2, LU.TXD
        addi r4, 1
        st r4, [TX_TAIL]
        jmp loop

full:   ld r6, [RX_TAIL]        ; only now: the host may have made room
        addi r6, RX_SIZE-1
        addi r6, 1
        cmp r5, r6
        bnz keep
        ld r2, [LOST]
        addi r2, 1
        st r2, [LOST]
        ldih r7, AFTER_LOSS_HIGH
        jmp send
