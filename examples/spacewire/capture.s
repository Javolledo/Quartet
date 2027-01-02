; Thread 0. Reserve sixteen consecutive slots before entering each block.
; If the last slot of the next block is clear, the reader has passed all
; its earlier slots too. Check while we still own four spare slots here.
; Spread the extra instructions so a burst of seven FCTs fits at 10 Mb/s.
;
; Subtracting the idle NULL (46) leaves a nonzero token for every other
; character, even data byte zero. Give the first NULL to the link state
; machine through word 1. Repeated NULLs never fill the capture FIFO.
        ldi   r0, 0
        ldi   r2, 0
        ld    r1, LU.RXD
slot0:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null0
        st    r1, [r0+16]
slot1:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null1
        st    r1, [r0+17]
        mov   r3, r0
slot2:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null2
        st    r1, [r0+18]
slot3:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null3
        st    r1, [r0+19]
slot4:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null4
        st    r1, [r0+20]
        addi  r3, 16
slot5:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null5
        st    r1, [r0+21]
slot6:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null6
        st    r1, [r0+22]
slot7:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null7
        st    r1, [r0+23]
        andi  r3, 127
slot8:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null8
        st    r1, [r0+24]
slot9:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null9
        st    r1, [r0+25]
slot10:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null10
        st    r1, [r0+26]
slot11:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null11
        st    r1, [r0+27]
        ld    r4, [r3+31]
        cmpi  r4, 0
        bnz   full
slot12:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null12
        st    r1, [r0+28]
slot13:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null13
        st    r1, [r0+29]
slot14:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null14
        st    r1, [r0+30]
slot15:  waite LU.RXF
        ld    r1, LU.RXD
        addi  r1, -46
        bz    null15
        st    r1, [r0+31]
        mov   r0, r3
        jmp   slot0

full:   st    r2, LU.CTRL
        signal PAIR0 | FAR0 | FARPAIR0
        jmp   slot12

null0:  st    r2, [1]
        jmp   slot0
null1:  st    r2, [1]
        jmp   slot1
null2:  st    r2, [1]
        jmp   slot2
null3:  st    r2, [1]
        jmp   slot3
null4:  st    r2, [1]
        jmp   slot4
null5:  st    r2, [1]
        jmp   slot5
null6:  st    r2, [1]
        jmp   slot6
null7:  st    r2, [1]
        jmp   slot7
null8:  st    r2, [1]
        jmp   slot8
null9:  st    r2, [1]
        jmp   slot9
null10:  st    r2, [1]
        jmp   slot10
null11:  st    r2, [1]
        jmp   slot11
null12:  st    r2, [1]
        jmp   slot12
null13:  st    r2, [1]
        jmp   slot13
null14:  st    r2, [1]
        jmp   slot14
null15:  st    r2, [1]
        jmp   slot15
