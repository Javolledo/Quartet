; cJTAG controller: sends a list of words, and keeps what the packets of OScan1 bring back.
; Data page:
;   [0] COUNT: number of pairs. Not 0 while there is a list; the thread clears it at the end.
;   [1] FLAGS (bit 0: set DIV and MID, bit 1: the TAP is not in Run-Test/Idle after this list, bit 2: this list was cut)
;   [2] DIV   [3] MID
;   [4..255] pairs of (TXC, DATA); the words of TDI get TDO in DATA.
.equ COUNT, 0
.equ FLAGS, 1
.equ BUF_OFF, 4
.equ CTRL_TX, 0x0081        ; TXEN | FABEN
.equ CTRL_BASE, 0x0083      ; and RXEN
.equ NO_TDO, 0x30           ; tag[1:0]: these words receive nothing
.equ FLAG_SET_DIV, 1
.equ FLAG_INSIDE, 2
.equ FLAG_CUT, 4            ; only the thread writes it

; The host can stop the thread in the middle of a list and start it again. The line unit does not stop with it.
        ld    r4, [COUNT]
clean:  ld    r0, LU.STAT           ; let it send what it has: a clock pulse that is cut can be too short
        tsti  r0, 3
        bnz   clean
        ldi   r0, CTRL_TX
        st    r0, LU.CTRL           ; the receiver forgets a part of a word
        ld    r0, LU.RXD            ; and this a word that nobody has read
        cmpi  r4, 0
        bz    main
        ldi   r0, FLAG_INSIDE + FLAG_CUT
        st    r0, [FLAGS]
done:   ldi   r0, 0
        st    r0, [COUNT]

main:   waite MAIL0                 ;! old MAIL0: start clears COUNT, so early wake loops back to main
        ld    r4, [COUNT]
        cmpi  r4, 0
        bz    main
        ld    r2, [FLAGS]
        tsti  r2, FLAG_SET_DIV
        bz    nodiv
        ld    r0, [2]
        st    r0, LU.DIV
        ld    r1, [3]
        st    r1, LU.MID
nodiv:  ldi   r0, BUF_OFF
        own   r0, r0

loop:   ld    r1, [r0]              ; TXC = (bits - 1) | (tag << 4)
        ld    r2, [r0+1]
        tsti  r1, NO_TDO
        bnz   blind
        mov   r3, r1                ; as many bits in the received word
        andi  r3, 0x0F
        swap  r3, r3
        li    r5, CTRL_BASE
        or    r3, r5
        st    r3, LU.CTRL
        st    r1, LU.TXC
        st    r2, LU.TXD
        waite LU.RXF
        ld    r3, LU.RXD
        st    r3, [r0+1]
twait:  ld    r3, LU.STAT           ; the last clock of TCKC still has its high part
        tsti  r3, 1
        bnz   twait
        addi  r0, 2
        djnz  r4, loop
        jmp   done
blind:  teste LU.TXE
        st    r1, LU.TXC
        st    r2, LU.TXD
        waite LU.TXE                ; the word is on its way
        jmp   twait
