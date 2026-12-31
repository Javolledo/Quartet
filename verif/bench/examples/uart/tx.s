.pin TX, uio0
.equ BIT, 521
.data 0, BIT
        hi TX
        ld r0, [0]
again:  waite MAIL0
        ld osr, [1]
        ldi r1, 8
        sync r0
        lo TX, t
bit:    waitt r0
        out TX, t
        djnz r1, bit
        waitt r0
        hi TX, t
        waitt r0
        waitt r0
        notify 1
        jmp again
