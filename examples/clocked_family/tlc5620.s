; A DAC TLC5620 of four outputs. Line unit: latch.v, which shifts DATA in. A fall of LOAD puts the last 11 bits
; (two of address, RNG, eight of data) in the latch of that output; a low LDAC moves the four latches to the outputs.
.pin LDAC, uio3

.equ LATCH, 0           ; four words: RNG in bit 8, the value below it
.equ OUT, 4             ; four words: what the outputs have
.equ LOADS, 8

        ld    r4, LU.RXD
        teste LU.EV0 | LU.EV1
next:   waite LU.EV0 | LU.EV1, get
        tsti  r7, 4
        bz    update                    ; only LDAC fell
        ld    r0, LU.RXS
        ld    r4, LU.RXD                ; so that the receiver stays free
        swap  r1, r0
        andi  r1, 6                     ; bits 10 and 9 of the word
        shr   r1, r1
        own   r1, r1
        li    r2, 0x1FF
        and   r0, r2
        st    r0, [r1+LATCH]
        ld    r0, [LOADS]
        addi  r0, 1
        st    r0, [LOADS]
        tstp  LDAC, 0
        bz    next
update: ld    r0, [LATCH]
        st    r0, [OUT]
        ld    r0, [LATCH+1]
        st    r0, [OUT+1]
        ld    r0, [LATCH+2]
        st    r0, [OUT+2]
        ld    r0, [LATCH+3]
        st    r0, [OUT+3]
        jmp   next
