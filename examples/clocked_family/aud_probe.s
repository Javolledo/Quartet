; The other end of an AUD port: SYNC and the four data wires at each fall of CK, into a ring of the page as
; SYNC << 7 | nibble << 3. Of a run of idle cycles only the first is kept. The host puts the addresses together. CK of
; 500 kHz at most. The port moves the wires 0 to 40 ns after the rise (SH7055 manual, figure 26.25). One thread.
.pin D0, uio0
.pin CK, uio4
.pin SYNC, uio5
.equ HEAD, 0            ; thread: words put in the ring
.equ RING, 128          ; 128 words

        ldi   r1, 0
        ldi   r3, 0
        st    r3, [HEAD]
        ldi   r4, RING
        mov   r2, r4
        own   r2, r2
loop:   waitp CK, 1
        waitp CK, 0
        in    D0, x4
        in    SYNC
        swap  r0, r7
        andi  r0, 0xF8
        cmpi  r0, 0x98                  ; idle: SYNC high and 3
        bnz   keep
        cmp   r0, r1
        bz    loop
keep:   mov   r1, r0
        st    r0, [r2]
        addi  r3, 1
        st    r3, [HEAD]
        mov   r2, r3
        andi  r2, 127
        or    r2, r4
        own   r2, r2
        jmp   loop
