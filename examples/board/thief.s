; Moves the time of a neighbour by one clock: adds 1 to a word of its page, where the PS/2 keyboard has the time that its
; clock stays high. No rule of PS/2 is broken, so only who compares the edges can tell.

.equ HIGH, 0x10E                ; word 14 of the page of thread 1

        li  r1, HIGH
        ld  r0, [r1]
        addi r0, 1
        st  r0, [r1]
end:    jmp end
