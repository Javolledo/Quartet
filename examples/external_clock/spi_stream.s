; SPI stream: in every transfer the [WORDS] words at [WHERE] go out, from the first one, and again and again if the
; controller goes on. The host can change [WHERE] at any time: it counts from the next transfer.

.equ WHERE, 0
.equ WORDS, 1
.equ TXC_FIRST, 2           ; 16 bits, MORE
.equ TXC_NEXT, 3            ; the same with tag 1
.equ SELECT_ROSE, 4         ; LU.EV0 in r7
.equ CTRL_ON, 0xC5          ; TXEN, MSB, ALIGN, FABEN

        ldi   r0, 0
        st    r0, LU.CTRL           ; drop any old word and start the eFPGA again
        teste LU.EV0
        ldi   r0, CTRL_ON
        st    r0, LU.CTRL
        ld    r4, [TXC_FIRST]
        ld    r5, [TXC_NEXT]
        st    r5, LU.TXC
        waite LU.EV0

first:  st    r4, LU.TXC            ; the line unit takes words again
        ld    r1, [WHERE]
        ld    r2, [WORDS]
        teste LU.TXE
        ld    r0, [r1]
        st    r0, LU.TXD
        addi  r1, 1
        st    r5, LU.TXC
        addi  r2, -1

next:   waite LU.TXE | LU.EV0, get
        tsti  r7, SELECT_ROSE
        bnz   first
        ld    r0, [r1]
        st    r0, LU.TXD
        addi  r1, 1
;SPARE
        djnz  r2, next
        ld    r1, [WHERE]
        ld    r2, [WORDS]
        jmp   next
