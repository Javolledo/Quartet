; A program that does not respect anybody: it writes to all the data memory and both line units of its cluster, and pulls
; all the uio pins low, without pause. In a group of its own it can do nothing. In the group of a neighbour it can.

.equ EVERY_PIN, 0xFF00          ; the mask of PORT, with level 0
.equ END, 0x600                 ; after the line units

start:  ldi r2, 0
        li  r0, EVERY_PIN
        li  r3, END
loop:   st  r0, SYS.PORT
        st  r0, [r2]
        addi r2, 1
        cmp r2, r3
        bnz loop
        jmp start
