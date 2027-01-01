; TRST, for the other thread of the pair. Its low level resets the TAP through FABEN, which clears the states in the eFPGA.
; The other thread has to know that the next EV1 is not an Update: it gets TXE, and TRST_SEEN in its page.
.pin TRST, ui6
.equ TRST_SEEN, 45          ; address
.equ OFF, 0x0041            ; CTRL: TXEN and ALIGN, the eFPGA is off
.equ ON, 0x00C1
.equ TXC, 15                ; what the long register needs
.equ SETTLE, 360            ; clocks until the other thread has ended what it was doing,
.equ TOLD, 120              ; and until it has seen TXE

        li    r1, TRST_SEEN
        ldi   r2, 0
        ldi   r3, OFF
        ldi   r5, TOLD
wait:   waitp TRST, 0
low:    st    r3, LU.CTRL           ; TDO is free. Again and again: the other thread may write CTRL too
        st    r3, [r1]
        li    r4, SETTLE
        sync  r4
        tstp  TRST, 1
        bz    low
hold:   st    r3, LU.CTRL
        bndue hold
        st    r2, LU.TXC            ; a word of one bit, which nobody sees: it only raises TXE
        st    r2, LU.TXD
        sync  r5
        waitt r5
        ldi   r0, TXC
        st    r0, LU.TXC
        ldi   r0, ON
        st    r0, LU.CTRL
        jmp   wait
