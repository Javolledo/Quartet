; JTAG controller (IEEE 1149.1).
; Data page:
;   [0] COUNT: number of (TXC, DATA) pairs. Not 0 while there is a list; the thread clears it at the end.
;   [1] FLAGS (bit 0: set DIV and MID, bit 1: the TAP is not back in Run-Test/Idle after this list, bit 2: this list was cut)
;   [2] DIV   [3] MID
;   [4..255] pairs of (TXC, DATA); TDI pairs overwrite DATA with captured TDO.

.equ COUNT, 0
.equ FLAGS, 1
.equ BUF_OFF, 4
.equ CTRL_TX, 0x0081       ; TXEN | FABEN: the receiver is off
.equ CTRL_BASE, 0x0083     ; TXEN | RXEN | FABEN (LSB first)
.equ TAG_TMS, 0x10         ; tag[0] = 1 -> TMS navigation (no RX)
.equ FLAG_SET_DIV, 1
.equ FLAG_INSIDE, 2
.equ FLAG_CUT, 4          ; only the thread writes it
.equ DIV_SUB, 0            ; nonzero only for negative control

; The host can stop the thread in the middle of a list and start it again. The line unit does not stop with it.
        ld    r4, [COUNT]
clean:  ld    r0, LU.STAT  ; let it send what it has: a clock pulse that is cut can be too short for the TAP
        tsti  r0, 3
        bnz   clean
        ldi   r0, CTRL_TX
        st    r0, LU.CTRL  ; the receiver forgets a part of a word
        ld    r0, LU.RXD   ; and this a word that nobody has read
        cmpi  r4, 0
        bz    main
        ldi   r0, FLAG_INSIDE + FLAG_CUT
        st    r0, [FLAGS]
done:   ldi   r0, 0
        st    r0, [COUNT]

main:   waite MAIL0        ;! old MAIL0: start clears COUNT, so early wake loops back to main
        ld    r4, [COUNT]
        cmpi  r4, 0
        bz    main
        ld    r2, [FLAGS]
        tsti  r2, FLAG_SET_DIV
        bz    nodiv
        ld    r0, [2]
        li    r1, DIV_SUB
        sub   r0, r1
        st    r0, LU.DIV
        ld    r1, [3]
        st    r1, LU.MID
nodiv:  ldi   r0, BUF_OFF
        own   r0, r0

loop:   ld    r1, [r0]     ; TXC = (bits - 1) | (tag << 4)
        ld    r2, [r0+1]   ; DATA
        tsti  r1, TAG_TMS
        bnz   tms

        ; TDI/TDO scan word: set RXNB = bits - 1, then shift and capture TDO
        mov   r3, r1
        andi  r3, 0x0F
        swap  r3, r3       ; bits-1 into bits 11:8 (RXNB)
        li    r5, CTRL_BASE
        or    r3, r5
        st    r3, LU.CTRL
        st    r1, LU.TXC
        st    r2, LU.TXD
        waite LU.RXF
        ld    r3, LU.RXD
        st    r3, [r0+1]
        jmp   next

tms:    teste LU.TXE       ; clear any prior TXE before queuing
        st    r1, LU.TXC
        st    r2, LU.TXD
        waite LU.TXE       ; wait until loaded into shifter
twait:  ld    r3, LU.STAT
        tsti  r3, 1        ; wait until SENDING == 0
        bnz   twait

next:   addi  r0, 2
        djnz  r4, loop
        jmp   done
