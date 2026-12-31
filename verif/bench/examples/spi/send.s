.pin CS, uio0
.equ N, 8
.data 0, 0x9600
        hi CS
        waite MAIL0
        ldi r1, 0x87
        ldih r1, 7
        st r1, LU.CTRL
        ldi r1, N-1
        st r1, LU.TXC
        ld r0, [0]
        lo CS
        st r0, LU.TXD
        waite LU.TXE
busy:   ld r2, LU.STAT
        tsti r2, 1
        bnz busy
        hi CS
        ld r3, LU.RXD
        st r3, [1]
        notify 1
end:    jmp end
