; XY2-100, the sending half: positions for the controller, status for the scan head. The line unit makes the timing.
; The ring has frames of three words: 16, 16 and 8 bits, with the bits of X and Y in turn. The host makes them.
.equ HEAD, 0            ; host: slot after the last frame, as a place in this page
.equ TAIL, 1            ; thread: slot of the last frame that went out. It stays in use, because it may be repeated
.equ REPEAT, 2          ; 1: without a new frame the last one goes out again. 0: the line rests
.equ TXC_LONG, 3        ; TXC of the first two words
.equ TXC_SHORT, 4       ; and of the last one, with its tag
.equ CTRL_ON, 5
.equ FIRST, 64          ; the ring: 64 slots up to the end of the page
.equ SLOT, 3
.equ PARTNER, 4         ; mask of signal: PAIR0, or 0 if nobody receives

        ldi   r0, 0
        st    r0, LU.CTRL       ; both directions and the eFPGA begin again
        st    r0, LU.TXC
        ld    r0, LU.RXD        ; clears both rfull and LU.RXF while RXEN is off
        teste LU.TXE | LU.EV0
        ld    r4, [TAIL]
        own   r4, r4
        ld    r5, [TXC_LONG]
        ld    r3, [TXC_SHORT]
        ld    r0, [CTRL_ON]
        st    r0, LU.CTRL
        signal PARTNER

; The next frame is chosen when the last word of this one is in the buffer: 12 bits before it starts at least.
choose: mov   r2, r4
        addi  r2, SLOT
        tsti  r2, 0xFF
        bnz   inside
        ldi   r2, FIRST
        own   r2, r2
inside: ld    r1, [HEAD]
        own   r1, r1
        cmp   r1, r2
        bz    empty
        mov   r4, r2

send:   ld    r0, LU.STAT
        tsti  r0, 2             ; the buffer is full
        bnz   send
        ld    r0, [r4]
        st    r5, LU.TXC        ; right before the word: head.v takes the end of the tag for the start of a frame
        st    r0, LU.TXD
full2:  ld    r0, LU.STAT
        tsti  r0, 2
        bnz   full2
        ld    r0, [r4+1]
        st    r0, LU.TXD
full3:  ld    r0, LU.STAT
        tsti  r0, 2
        bnz   full3
        st    r3, LU.TXC
        ld    r0, [r4+2]
        st    r0, LU.TXD
        st    r4, [TAIL]
        jmp   choose

empty:  ld    r1, [REPEAT]
        or    r1, r1
        bnz   send
        jmp   choose
