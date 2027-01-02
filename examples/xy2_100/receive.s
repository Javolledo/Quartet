; XY2-100, the receiving half: positions for the scan head, status for the controller. It runs in the partner of send.s,
; which starts the line unit. A frame has words of 16, 16 and 8 bits, the bits of X and Y in turn, and EV0 comes with its
; last word. Any other length is counted and thrown away. Without room a whole frame is lost, and counted too.
.equ HEAD, 0            ; thread: slot of the next frame, as a place in this page
.equ TAIL, 1            ; host: slot of the oldest frame that it has not read
.equ LOST, 2            ; frames without room
.equ BAD, 3             ; frames that did not have 20 bits
.equ FIRST, 64          ; the ring: 64 slots up to the end of the page. One is always free
.equ SLOT, 3

        teste MAIL0
        waite MAIL0
        ld    r4, [HEAD]
        own   r4, r4

frame:  waite LU.RXF            ;! old LU.RXF: send.s reads LU.RXD before signal PARTNER
        ld    r1, LU.RXD
        teste LU.EV0            ;! old LU.EV0: send.s clears LU.EV0 before signal PARTNER
        bnz   bad
        st    r1, [r4]
        waite LU.RXF
        ld    r1, LU.RXD
        teste LU.EV0
        bnz   bad
        st    r1, [r4+1]
        waite LU.RXF
        ld    r0, LU.STAT
        ld    r1, LU.RXD
        teste LU.EV0
        bz    long
        swap  r0, r0
        andi  r0, 0xF0          ; bits of this word minus one
        cmpi  r0, 0x70
        bnz   bad
        st    r1, [r4+2]
        mov   r2, r4
        addi  r2, SLOT
        tsti  r2, 0xFF
        bnz   inside
        ldi   r2, FIRST
        own   r2, r2
inside: ld    r0, [TAIL]
        own   r0, r0
        cmp   r0, r2
        bz    lost
        mov   r4, r2
        st    r4, [HEAD]
        jmp   frame

lost:   ld    r0, [LOST]
        addi  r0, 1
        st    r0, [LOST]
        jmp   frame

long:   waite LU.RXF            ; until the end of this frame
        ld    r1, LU.RXD
        teste LU.EV0
        bz    long
bad:    ld    r0, [BAD]
        addi  r0, 1
        st    r0, [BAD]
        jmp   frame
