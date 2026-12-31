; Second half of the instructions of threads.s: shifts to and from pins, branches, jumps, time and flags.
        ldi   r0, 0x40
        own   r0, r0
        li    r6, 0x8001
        out   uo7
        st    r6, [r0+26]         ;= 0x4000 out
        li    r6, 0x8001
        out   uo7, msb
        st    r6, [r0+27]         ;= 0x0002 out-msb
        li    r6, 0x1234
        out   uo0, x4
        st    r6, [r0+28]         ;= 0x0123 out-x4
        li    r6, 0x1234
        out   uo0, msb, x4
        st    r6, [r0+29]         ;= 0x2340 out-msb-x4
        li    r7, 0xFFFF
        in    ZERO
        st    r7, [r0+30]         ;= 0x7FFF in
        li    r7, 0xFFFF
        in    ZERO, msb
        st    r7, [r0+31]         ;= 0xFFFE in-msb

; One bit of r3 per branch, the first one highest: 0 the branch was taken, 1 it was not.
        ldi   r3, 0
        ldi   r4, 5
        shl   r3, r3
        cmpi  r4, 5
        bz    b1
        addi  r3, 1
b1:     shl   r3, r3
        cmpi  r4, 6
        bz    b2
        addi  r3, 1
b2:     shl   r3, r3
        cmpi  r4, 6
        bnz   b3
        addi  r3, 1
b3:     shl   r3, r3
        cmpi  r4, 5
        bnz   b4
        addi  r3, 1
b4:     shl   r3, r3
        cmpi  r4, 6
        bn    b5
        addi  r3, 1
b5:     shl   r3, r3
        cmpi  r4, 5
        bn    b6
        addi  r3, 1
b6:     shl   r3, r3
        cmpi  r4, 4
        bnn   b7
        addi  r3, 1
b7:     shl   r3, r3
        cmpi  r4, 6
        bnn   b8
        addi  r3, 1
b8:     shl   r3, r3
        tsti  r4, 4
        bz    b9
        addi  r3, 1
b9:     shl   r3, r3
        tsti  r4, 2
        bz    b10
        addi  r3, 1
b10:    li    r2, 30000
        sync  r2
        shl   r3, r3
        bdue  b11
        addi  r3, 1
b11:    shl   r3, r3
        bndue b12
        addi  r3, 1
b12:    ldi   r2, 0
        sync  r2
        shl   r3, r3
        bdue  b13
        addi  r3, 1
b13:    shl   r3, r3
        bndue b14
        addi  r3, 1
b14:    li    r1, 0x8000
        ldi   r2, 1
        shl   r3, r3
        cmp   r1, r2
        bn    b15
        addi  r3, 1
b15:    shl   r3, r3
        cmp   r2, r1
        bn    b16
        addi  r3, 1
b16:    st    r3, [r0+32]         ;= 0x55A6 branches

        ldi   r4, 1
        jmp   past
        ldi   r4, 2
past:   st    r4, [r0+33]         ;= 0x0001 jmp
        ldi   r1, 5
        ldi   r2, 0
again:  addi  r2, 1
        djnz  r1, again
        st    r2, [r0+34]         ;= 0x0005 djnz-count
        st    r1, [r0+35]         ;= 0x0000 djnz-end
        ldi   r4, 0
        call  sub16
        addi  r4, 1
        st    r4, [r0+36]         ;= 0x0011 call-ret
        jal   r1, linked
linked: st    r1, [r0+37]         ;= linked +t jal

        now   r1
        ldi   r2, 200
        sync  r2
        waitt r2
        now   r3
        waitt r2
        now   r4
        sub   r4, r3
        sub   r3, r1
        st    r3, [r0+38]         ;= 0x00D4 sync-waitt
        st    r4, [r0+39]         ;= 0x00C8 waitt-period
        now   r1
        mov   r4, r1
        ldi   r2, 200
        add   r4, r2
        at    r4
        waitt r2
        now   r4
        sub   r4, r1
        st    r4, [r0+40]         ;= 0x00CC at

        ldi   r3, 0
        shl   r3, r3
        tstp  ZERO, 0
        bz    w1
        addi  r3, 1
w1:     shl   r3, r3
        tstp  ZERO, 1
        bz    w2
        addi  r3, 1
w2:     shl   r3, r3
        waitp ZERO, 0
        bz    w3
        addi  r3, 1
w3:     ldi   r2, 200
        shl   r3, r3
        now   r1
        sync  r2
        waitp ZERO, 1, to
        now   r4
        bz    w4
        addi  r3, 1
w4:     sub   r4, r1
        st    r3, [r0+41]         ;= 0x000A waitp-tstp
        st    r4, [r0+42]         ;= 0x00D0 waitp-to

        ldi   r3, 0
        signal SELF0
        shl   r3, r3
        teste MAIL0
        bz    f1
        addi  r3, 1
f1:     shl   r3, r3
        teste MAIL0
        bz    f2
        addi  r3, 1
f2:     signal SELF0 | SELF1
        waite MAIL0 | MAIL1, get
        st    r7, [r0+43]         ;= 0x0003 waite-get
        ldi   r2, 100
        sync  r2
        shl   r3, r3
        waite MAIL0, to
        bz    f3
        addi  r3, 1
f3:     st    r3, [r0+44]         ;= 0x0004 signal-teste
        li    r7, 0xFFFF
        teste MAIL0, get
        st    r7, [r0+45]         ;= 0x0000 teste-get

        notify 1
end:    jmp   end

sub16:  addi  r4, 16
        ret
