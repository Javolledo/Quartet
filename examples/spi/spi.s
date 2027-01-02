; SPI controller for modes 0 to 3, 8 to 32 bit words, zero-gap bursts.
; Data page:
;   [0] CTRL1, never 0 while there is a transfer; the thread clears it at the end.
;   [1] TXC1   [2] COUNT
;   [3] FLAGS (bit 0: keep CS low at the end, bit 1: dual width, bit 2: CS is low from the transfer before,
;              bit 3: fast dual (div<=12), bit 4: nothing since the start of the thread)
;   [4] DIV    [5] MID   [6] CTRL2  [7] TXC2|MORE
;   [8..255] in-place TX/RX buffer

.pin CS, uio0
.equ CTRL1, 0
.equ FLAGS, 3
.equ BUF_OFF, 8
.equ CTRL_OFF, 0x80        ; only FABEN: transmitter and receiver are off
.equ TXC_MORE, 0x400
.equ FLAG_HOLD_CS, 1
.equ FLAG_DUAL, 2
.equ FLAG_CONTINUE, 4
.equ FLAG_FAST_DUAL, 8
.equ FLAG_STARTED, 16
.equ TXC_XOR, 0            ; nonzero only for negative control

; The host can stop the thread in the middle of a transfer and start it again. The line unit does not stop with it.
; r7 at `main`: FLAGS of the transfer before, with FLAG_HOLD_CS if CS is low. Here it is high.
start:  hi    CS
clean:  ld    r0, LU.STAT  ; let it send what it has
        tsti  r0, 3
        bnz   clean
        ldi   r0, CTRL_OFF
        st    r0, LU.CTRL  ; the receiver forgets a part of a word
        ld    r0, LU.RXD   ; and this a word that nobody has read
        ldi   r7, FLAG_STARTED
        st    r7, [FLAGS]  ; the host reads it: a transfer that it was waiting for has been cut
        jmp   free

done:   ld    r7, [FLAGS]
        tsti  r7, FLAG_HOLD_CS
        bnz   free
        hi    CS
free:   ldi   r0, 0
        st    r0, [CTRL1]

main:   waite MAIL0        ;! old MAIL0: start clears CTRL1, so early wake loops back to main
        ld    r0, [CTRL1]
        cmpi  r0, 0
        bz    main
        ld    r2, [FLAGS]
        tsti  r2, FLAG_CONTINUE
        bz    new
        tsti  r7, FLAG_HOLD_CS
        bz    start        ; the select that it belongs to has been cut: say so again, because this header hid it
        jmp   kept
new:    hi    CS           ; a call that was cut can have left it low
kept:   ld    r3, [4]
        st    r3, LU.DIV
        ld    r3, [5]
        st    r3, LU.MID
        li    r2, TXC_XOR << 8
        xor   r0, r2
        st    r0, LU.CTRL
        ld    r1, [1]
        li    r2, TXC_XOR
        xor   r1, r2
        st    r1, LU.TXC   ; set mode tag so SCK settles to CPOL before CS falls
        li    r5, TXC_MORE
        or    r5, r1
        ld    r4, [2]
        cmpi  r4, 0
        bz    done
        ldi   r0, BUF_OFF
        own   r0, r0
        lo    CS
        ld    r2, [FLAGS]
        tsti  r2, FLAG_DUAL
        bnz   dual

        cmpi  r4, 1
        bz    one
        st    r5, LU.TXC
        ld    r2, [r0]
        st    r2, LU.TXD
        cmpi  r4, 2
        bz    two
        ld    r2, [r0+1]
        st    r2, LU.TXD
        addi  r4, -3
        bz    last_tx
burst:  waite LU.RXF
        ld    r3, LU.RXD
        st    r3, [r0]
        ld    r2, [r0+2]
        st    r2, LU.TXD
        addi  r0, 1
        djnz  r4, burst
last_tx:
        waite LU.RXF
        ld    r3, LU.RXD
        st    r3, [r0]
        st    r1, LU.TXC   ; clear MORE for the final word
        ld    r2, [r0+2]
        st    r2, LU.TXD
        addi  r0, 1
        jmp   drain2

two:    st    r1, LU.TXC
        ld    r2, [r0+1]
        st    r2, LU.TXD
drain2: waite LU.RXF
        ld    r3, LU.RXD
        st    r3, [r0]
        waite LU.RXF
        ld    r3, LU.RXD
        st    r3, [r0+1]
        jmp   done

one:    ld    r2, [r0]
        st    r2, LU.TXD
        waite LU.RXF
        ld    r3, LU.RXD
        st    r3, [r0]
        jmp   done

; Odd word widths above 16 bits alternate two half-word widths without a gap.
; r1 = CTRL2, r3 = TXC2 | MORE, r5 = TXC1 | MORE, r7 = preloaded next TX word.
; When div <= 12 (FLAG_FAST_DUAL), bit 0 of the active half has already arrived
; by the time CTRL is updated, avoiding the 16-clock STAT poll.
dual:   ld    r1, [6]
        ld    r3, [7]
        tsti  r2, FLAG_FAST_DUAL
        bnz   fdual

        addi  r4, -1
        bz    dlast_pair
        st    r5, LU.TXC
        ld    r2, [r0]
        st    r2, LU.TXD
        st    r3, LU.TXC
        ld    r2, [r0+1]
        st    r2, LU.TXD
dwait0: ld    r2, LU.STAT
        swap  r2, r2
        tsti  r2, 0x0F
        bz    dwait0
        st    r1, LU.CTRL
        st    r5, LU.TXC
        ld    r7, [r0+2]
dcont:  waite LU.RXF
        st    r7, LU.TXD
        ld    r6, LU.RXD
dwait2: ld    r2, LU.STAT
        swap  r2, r2
        tsti  r2, 0x0F
        bz    dwait2
        ld    r2, [0]
        st    r2, LU.CTRL
        st    r6, [r0]
        cmpi  r4, 1
        bnz   dmore
        andi  r3, 0xFF
dmore:  st    r3, LU.TXC
        ld    r7, [r0+3]
        waite LU.RXF
        st    r7, LU.TXD
        ld    r6, LU.RXD
dwait1: ld    r2, LU.STAT
        swap  r2, r2
        tsti  r2, 0x0F
        bz    dwait1
        st    r1, LU.CTRL
        st    r6, [r0+1]
        addi  r0, 2
        st    r5, LU.TXC
        ld    r7, [r0+2]
        djnz  r4, dcont
        jmp   ddrain
dlast_pair:
        st    r5, LU.TXC
        ld    r2, [r0]
        st    r2, LU.TXD
        andi  r3, 0xFF
        st    r3, LU.TXC
        ld    r2, [r0+1]
        st    r2, LU.TXD
dwait3: ld    r2, LU.STAT
        swap  r2, r2
        tsti  r2, 0x0F
        bz    dwait3
        st    r1, LU.CTRL
        jmp   ddrain

; Fast dual path for 4 <= div <= 12 (no STAT poll): 16 instructions (64 clks) < 17*4 = 68 clks.
; r1 = CTRL2, r2 = CTRL1, r3 = TXC2|MORE, r5 = TXC1|MORE, r7 = preloaded next TX word.
fdual:  ld    r2, [0]
        addi  r4, -1
        bz    flast_pair
        st    r5, LU.TXC
        ld    r6, [r0]
        st    r6, LU.TXD
        st    r3, LU.TXC
        ld    r6, [r0+1]
        st    r6, LU.TXD
        st    r5, LU.TXC
        ld    r7, [r0+2]
        st    r1, LU.CTRL  ; clock 24: after bit 0 (<=17), before next half (>=36)
        addi  r4, -1
        bz    flast_cont
fcont:  waite LU.RXF
        st    r7, LU.TXD
        ld    r6, LU.RXD
        st    r6, [r0]
        st    r2, LU.CTRL  ; clock 20: after bit 0, before half 2 ends (>=32)
        st    r3, LU.TXC
        ld    r7, [r0+3]
        waite LU.RXF
        st    r7, LU.TXD
        ld    r6, LU.RXD
        st    r6, [r0+1]
        st    r1, LU.CTRL  ; clock 16: after bit 0, before half 1 ends (>=36)
        addi  r0, 2
        st    r5, LU.TXC
        ld    r7, [r0+2]
        djnz  r4, fcont
flast_cont:
        waite LU.RXF
        st    r7, LU.TXD
        ld    r6, LU.RXD
        st    r6, [r0]
        st    r2, LU.CTRL
        andi  r3, 0xFF     ; clear MORE for the final half-word
        st    r3, LU.TXC
        ld    r7, [r0+3]
        waite LU.RXF
        st    r7, LU.TXD
        ld    r6, LU.RXD
        st    r6, [r0+1]
        st    r1, LU.CTRL
        addi  r0, 2
        jmp   ddrain
flast_pair:
        st    r5, LU.TXC
        ld    r6, [r0]
        st    r6, LU.TXD
        andi  r3, 0xFF
        st    r3, LU.TXC
        ld    r6, [r0+1]
        st    r6, LU.TXD
        nop
        st    r1, LU.CTRL

ddrain: waite LU.RXF
        ld    r2, LU.RXD
        st    r2, [r0]
        waite LU.RXF
        ld    r2, LU.RXD
        st    r2, [r0+1]
        jmp   done
