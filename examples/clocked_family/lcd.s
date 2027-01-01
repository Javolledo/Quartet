; Keeps every byte that the controller of a ST7735 sends, with its D/CX, from the start of a buffer to its end. Line
; unit: lcd.v, which gives words of 9 bits. The loop takes 6 instructions (24 clocks); a byte at 15 MHz takes 32.
.equ NEXT, 0            ; thread: address of the next word to write
.equ END, 1             ; host: one past the buffer
.equ LOST, 2            ; thread: 1 once the buffer was full and a byte came

        ld    r1, [NEXT]
        ld    r2, [END]
        ld    r0, LU.RXD
take:   waite LU.RXF
        ld    r0, LU.RXD
        st    r0, [r1]
        addi  r1, 1
        st    r1, [NEXT]
        cmp   r1, r2
        bnz   take
full:   waite LU.RXF
        ld    r0, LU.RXD
        ldi   r0, 1
        st    r0, [LOST]
        jmp   full
