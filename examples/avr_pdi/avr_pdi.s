; PDI programmer. The line unit makes the clock and the frames, also when this thread does nothing. The thread only
; keeps two rings in its page. The host computer builds the words of the first one and checks those of the second.
; A word to send: bits 11:0 go to the wire, bit 0 first. Bits 14:12 are the tag of the line unit, see avr_pdi.v.
; With bit 15 nothing is sent: the thread sets the tag for the time between words, and waits 8 clocks for each unit
; of bits 11:0.
.equ TX_HEAD, 0         ; host: words put in the transmit ring
.equ TX_TAIL, 1         ; thread: words taken from it
.equ RX_HEAD, 2         ; thread: frames put in the receive ring
.equ RX_TAIL, 3         ; host: frames taken from it
.equ LOST, 4            ; thread: frames dropped because the receive ring was full
.equ CUT, 5             ; thread: it was stopped with words in the ring, and has dropped them
.equ TX_RING, 64
.equ TX_SIZE, 64
.equ RX_RING, 128       ; 128 words
.equ LAST_BIT, 11       ; TXC: 12 bits
.equ TAGS, 0x70
.equ ORDER, 0x80        ; bit 15, in the high byte

; r3 RX_RING, which is also its size. r4 words taken from the transmit ring. r5 frames put in the receive ring.
; r6 value of r5 at which that ring is full.
        ldi   r3, RX_RING
        ld    r5, [RX_HEAD]     ; 0 after a load: a thread that is started again goes on where it was
        ld    r4, [TX_HEAD]
        ld    r0, [TX_TAIL]
        cmp   r0, r4
        bz    begin
        st    r4, [TX_TAIL]     ; the word at the tail may be on the wire or not, and twice would be another instruction
        st    r3, [CUT]
begin:
        mov   r6, r5            ; full as far as it knows: the first frame makes it look

loop:   teste LU.RXF            ;! old LU.RXF: unread frame arrived while stopped goes to RX_RING (avr_pdi.py:163 flushes)
        bz    send
        ld    r1, LU.RXD
        cmp   r5, r6
        bz    look
keep:   own   r2, r5
        or    r2, r3
        st    r1, [r2]
        addi  r5, 1
        st    r5, [RX_HEAD]
        jmp   loop

look:   ld    r6, [RX_TAIL]     ; only now: the host may have made room
        add   r6, r3
        cmp   r5, r6
        bnz   keep
        ld    r2, [LOST]
        addi  r2, 1
        st    r2, [LOST]
        jmp   loop

send:   ld    r1, LU.STAT
        tsti  r1, 2             ; the transmit buffer is full
        bnz   loop
        ld    r1, [TX_HEAD]
        cmp   r1, r4
        bz    loop
        mov   r1, r4
        andi  r1, TX_SIZE-1
        addi  r1, TX_RING
        own   r1, r1
        ld    r2, [r1]
        swap  r1, r2
        tsti  r1, ORDER
        bnz   order
        andi  r1, TAGS
        addi  r1, LAST_BIT
        st    r1, LU.TXC
        st    r2, LU.TXD
taken:  addi  r4, 1
        st    r4, [TX_TAIL]
        jmp   loop

order:  ld    r0, LU.STAT       ; first the words before it
        tsti  r0, 3
        bnz   order
        andi  r1, TAGS
        st    r1, LU.TXC
        shl   r2, r2            ; the lower 12 bits, times 8
        shl   r2, r2
        shl   r2, r2
        shl   r2, r2
        shr   r2, r2
        sync  r2
pause:  bndue pause
        jmp   taken
