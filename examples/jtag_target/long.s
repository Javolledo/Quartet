; Goes behind jtag_target.s if there is a register of 33 to 64 bits.
; The long register, 33 to 64 bits. Its first n - 32 bits are in the CRC register and the last 32 pass through here, in
; words: two of them are always on their way, in r1 and r2, the older one in r1.
        ld    r1, [HEAR]
long:   st    r1, LU.CTRL           ; no Update comes this way: see long_update
fill:   ld    r4, [PTR]
        ld    r1, [r4]
        st    r1, LU.TXD
        ld    r2, [r4+1]
        st    r2, LU.TXD
        st    r4, [LIVE]
        ldi   r4, 0
long_idle:
        teste LU.RXF | LU.EV0 | LU.EV1, get
        bnz   long_event
        ld    r7, [REQUEST]
        addi  r7, -1
        bnn   long_serve
        jmp   long_idle
long_event:
        cmpi  r7, EV0
        bz    leave
        bnn   long_end
        mov   r1, r2
        ld    r2, LU.RXD
        st    r2, LU.TXD
        jmp   long_idle
long_end:
        cmpi  r7, EV0 | EV1
        bnn   long_reset            ; Select-IR and one clock later Test-Logic-Reset
        ld    r4, [TRST]
        or    r4, r4
        bz    long_update
long_reset:
        ld    r1, [MUTE]
        st    r1, LU.CTRL
        li    r1, ON
        st    r1, LU.CTRL
        teste LU.TXE | LU.RXF
        jmp   reset
leave:  st    r5, LU.SEEDH
        st    r4, LU.SEEDL
        st    r4, LU.CRCL
        ld    r7, [MUTE]            ; a word may have come after the edge that empties the transmitter
        st    r7, LU.CTRL
        li    r7, ON
        st    r7, LU.CTRL
        teste LU.TXE | LU.RXF
        jmp   poly + LONG_IR * (long_poly - poly)

long_update:
        addi  r3, 1
        st    r3, [r0+BEFORE]
        st    r1, PAIR.9
        st    r2, PAIR.10
        ld    r1, LU.CRCH
        ld    r2, LU.CRCL
        st    r4, LU.CRCL
        st    r7, PAIR.8            ; RXF: the last word is not whole
        ld    r4, [MUTE]
        st    r4, LU.CTRL           ; the transmitter forgets what it had
        ld    r4, [HEAR]
        st    r4, LU.CTRL
        ld    r4, [PTR]
        ld    r7, [r4]
        st    r7, LU.TXD
        st    r1, [r0+VALUEH]
        st    r2, [r0+VALUEL]
        ld    r1, LU.STAT
        st    r1, PAIR.12
        ld    r1, LU.RXD
        st    r1, PAIR.11
        mov   r1, r7
        ld    r2, [r4+1]
        st    r2, LU.TXD
        st    r4, [LIVE]
        ldi   r4, 0
        st    r3, [r0+AFTER]
        notify 1
        jmp   long_idle

long_serve:
        tstp  LU.LINE3, 1
        bz    long_idle
        ld    r1, [NEWH]
        ld    r2, [NEWL]
        teste LU.EV0 | LU.EV1, get
        bnz   long_event
        ld    r4, [REQUEST]
        addi  r4, -1
        st    r1, [r4+SEEDH]
        st    r2, [r4+SEEDL]
        ld    r7, [NEWPTR]
        st    r7, [PTR]
        cmp   r4, r0
        ldi   r4, 0
        bnz   long_served
        st    r1, LU.SEEDH
        st    r2, LU.SEEDL
        teste LU.EV0 | LU.EV1, get
        bnz   long_event
        tstp  LU.LINE3, 1
        bz    restore
        ld    r7, [MUTE]
        st    r7, LU.CTRL
        ld    r7, [HEAR]
        st    r7, LU.CTRL
        st    r4, LU.CRCL
        st    r4, [REQUEST]
        jmp   fill
long_served:
        st    r4, [REQUEST]
restore:
        ld    r4, [LIVE]
        ld    r1, [r4]
        ld    r2, [r4+1]
        ldi   r4, 0
        jmp   long_idle
