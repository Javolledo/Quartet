; Thread 3. Page 3 holds 256 host words. All counts wrap at 65536.
; r0 = N-Chars scheduled since reset. r1 = number removed from the ring.
; r2 = receive limit promised. r5 = drop through the next packet end.
        ldi   r1, 0
        ldi   r5, 0
        ldi   r6, 11
        teste MAIL1
park:   waite MAIL1
        teste MAIL0
        teste LU.EV0
        ldi   r0, 0
        st    r0, PAIR.11
        st    r0, PAIR.0
        ld    r2, PAIR.2
        st    r2, PAIR.4
again:  teste MAIL0
        bnz   stop
        ld    r3, PAIR.8
        cmpi  r3, 0
        bnz   tick

; Outstanding <= 56, including EOP and EEP. Keep one slot for an
; extra EEP on error. Subtraction also works across a counter wrap.
room:   mov   r3, r2
        ld    r7, PAIR.2
        sub   r3, r7
        cmpi  r3, 49
        bnn   packet
        mov   r3, r2
        ld    r7, PAIR.3
        sub   r3, r7
        cmpi  r3, 248
        bnn   packet
        ld    r7, PAIR.0
        cmpi  r7, 0
        bnz   again
        addi  r2, 8
        ldi   r3, 75
        st    r3, PAIR.10
        li    r3, 0x2e3           ; FCT then NULL, ESC parity is zero
        st    r3, PAIR.0
        ldi   r3, 240             ; reset can cancel the word before its last edge
        sync  r3
        waite LU.EV0, to
        bz    stop
        st    r2, PAIR.4
        jmp   again

packet: ld    r7, PAIR.6
        cmp   r1, r7
        bz    again
        cmpi  r5, 0
        bnz   drop
        ld    r7, PAIR.5
        cmp   r0, r7
        bz    again
        ld    r7, PAIR.0
        cmpi  r7, 0
        bnz   again
        own   r4, r1
        ld    r6, [r4]
        addi  r0, 1
        st    r0, PAIR.11
        mov   r4, r6
        andi  r4, 15
        ld    r3, [r4]
        st    r3, PAIR.10
        st    r6, PAIR.0
taken:  addi  r1, 1
        st    r1, PAIR.7
        jmp   again

tick:   ld    r7, PAIR.1
        cmpi  r7, 5
        bnz   room
        ld    r7, PAIR.0
        cmpi  r7, 0
        bnz   again
        ldi   r4, 29
        st    r4, PAIR.10
        st    r3, PAIR.0
        st    r7, PAIR.8
        jmp   again
stop:   tsti  r6, 2
        bnz   park
        ldi   r5, 1
        jmp   park
drop:   own   r4, r1
        ld    r6, [r4]
        tsti  r6, 2
        bz    taken
        ldi   r5, 0
        jmp   taken
