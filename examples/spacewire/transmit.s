; Thread 2. Thread 3 publishes TXC before SLOT. Even and odd turns
; alternate tag 3, so we never have to read or invert the previous tag.
; A short control comes with a NULL in its high bits. Every word gives
; at least twelve instructions, even when arriving between two NULLs.
.equ SLOT, 0
.equ CONTROL, 10
.equ NULL, 47
.equ ESC8, 23
        ldi   r0, 0
        ldi   r6, 128
        teste MAIL1
park:   st    r0, LU.CTRL
        waite MAIL1
        teste MAIL0
        st    r0, [SLOT]
        teste LU.TXE
        ldi   r1, 129
        st    r1, LU.CTRL
        ldi   r1, NULL
        ldi   r2, ESC8+128
        st    r2, LU.TXC
        st    r1, LU.TXD

even:   teste MAIL0
        bnz   stop
        ld    r1, [SLOT]
        cmpi  r1, 0
        bz    empty0
        ld    r2, [CONTROL]
        st    r0, [SLOT]
send0:  st    r2, LU.TXC
        waite LU.TXE
        st    r1, LU.TXD
odd:    teste MAIL0
        bnz   stop
        ld    r1, [SLOT]
        cmpi  r1, 0
        bz    empty1
        ld    r2, [CONTROL]
        st    r0, [SLOT]
        or    r2, r6
send1:  st    r2, LU.TXC
        waite LU.TXE
        st    r1, LU.TXD
        jmp   even
empty0: ldi   r1, NULL
        ldi   r2, ESC8
        jmp   send0
empty1: ldi   r1, NULL
        ldi   r2, ESC8+128
        jmp   send1

; Stop before changing either wire. S goes low first, then D.
stop:   st    r6, LU.CTRL
        ldi   r1, 32
        st    r1, LU.TXC
        nop
        nop
        jmp   park
