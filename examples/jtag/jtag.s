; JTAG controller (IEEE 1149.1).
; Data page:
;   [0] COUNT (number of (TXC, DATA) pairs)
;   [1] FLAGS (bit 0: update DIV/MID)
;   [2] DIV   [3] MID
;   [4..255] pairs of (TXC, DATA); TDI pairs overwrite DATA with captured TDO.

.equ BUF_OFF, 4
.equ CTRL_BASE, 0x0083     ; TXEN | RXEN | FABEN (LSB first)
.equ TAG_TMS, 0x10         ; tag[0] = 1 -> TMS navigation (no RX)
.equ FLAG_SET_DIV, 1
.equ DIV_SUB, 0            ; nonzero only for negative control

main:   waite MAIL0
        ld    r2, [1]
        tsti  r2, FLAG_SET_DIV
        bz    nodiv
div_w:  ld    r0, LU.STAT  ; DIV restarts bit timers: wait until transmitter is idle
        tsti  r0, 1
        bnz   div_w
        ld    r0, [2]
        li    r1, DIV_SUB
        sub   r0, r1
        st    r0, LU.DIV
        ld    r1, [3]
        st    r1, LU.MID
nodiv:  ld    r4, [0]
        cmpi  r4, 0
        bz    done
        ldi   r0, BUF_OFF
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

done:   notify 1
        jmp   main
