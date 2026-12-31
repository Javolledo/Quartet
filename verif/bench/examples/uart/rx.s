.pin RX, ui3
.data 0, 521
.data 1, 772
        ld r0, [0]
        ld r1, [1]
again:  ldi r2, 8
        waitp RX, 0
        sync r1
bit:    waitt r0
        in RX
        djnz r2, bit
        swap r3, isr
        andi r3, 255
        st r3, [2]
        waitt r0
        waitp RX, 1
        notify 1
        jmp again
