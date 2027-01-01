; Goes behind jtag_target.s if there is a mailbox.
; Mailbox, 18 bits: a word, and two flags. What the controller sees: there is room, there is a word. What it answers:
; keep this word, I have read yours. An answer counts only if its flag was shown. Until the rings have been looked at
; Capture shows no flag, so a controller that is too fast tries again and loses nothing. What was found too late for one
; scan is in SEED and READY for the next one.
.equ READY, VALUEH

        jmp   new_mail
mailbox:
        ld    r7, [SHOWN]
        or    r7, r7
        bnz   answer
        st    r4, LU.CRCL
        ld    r7, [r0+READY]
        st    r7, [SHOWN]
        jmp   mail
answer: st    r4, LU.SEEDL
        st    r4, LU.CRCL
        st    r4, [r0+READY]
        and   r2, r7
        st    r4, [SHOWN]
        bnn   no_word
        ld    r7, [IN_HEAD]
        mov   r4, r7
        andi  r4, 31
        addi  r4, RINGS
        ldih  r4, PARTNER
        st    r1, [r4]
        ldi   r4, 0
        addi  r7, 1
        st    r7, [IN_HEAD]
        notify 1
no_word:
        shl   r2, r2
        bnn   mail
        ld    r1, [OUT_TAIL]
        addi  r1, 1
        st    r1, [OUT_TAIL]
        jmp   mail
new_mail:
        st    r4, [r0+READY]
mail:   teste LU.EV0 | LU.EV1 | LU.TXE, get
        bnz   event
        ldi   r2, 0
        ld    r1, [OUT_HEAD]
        ld    r7, [OUT_TAIL]
        sub   r1, r7
        bz    no_out
        ldih  r2, 0x40
no_out: teste LU.EV0 | LU.EV1 | LU.TXE, get
        bnz   event
        ld    r1, [IN_HEAD]
        ld    r7, [IN_TAIL]
        sub   r1, r7
        cmpi  r1, 32
        bnn   full
        or    r2, r5
full:   teste LU.EV0 | LU.EV1 | LU.TXE, get
        bnz   event
        ld    r7, [SHOWN]
        cmp   r7, r2
        bnz   show
        ld    r1, [REQUEST]
        addi  r1, -1
        bnn   serve
        jmp   mail
show:   ld    r1, [OUT_TAIL]
        andi  r1, 31
        addi  r1, RINGS + 32
        ldih  r1, PARTNER
        ld    r1, [r1]
        teste LU.EV0 | LU.EV1 | LU.TXE, get
        bnz   event
        st    r1, LU.SEEDH
        st    r2, LU.SEEDL
        st    r2, [r0+READY]
        tstp  LU.LINE3, 1
        bz    mail
        st    r4, LU.CRCL
        st    r2, [SHOWN]
        jmp   mail
