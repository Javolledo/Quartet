; Full-duplex I2S controller (UM11732). The line unit generates SCK, WS, SD_OUT and
; samples SD_IN. This thread keeps TX and RX rings in its page, alternates WS via
; TXC.tag[0], drops whole stereo frames on RX overflow, and realigns on RUN 0 -> 1.
.equ TX_HEAD, 0         ; host: 16-bit words put in TX ring (whole stereo frames)
.equ TX_TAIL, 1         ; thread: 16-bit words taken from TX ring
.equ RX_HEAD, 2         ; thread: 16-bit words put in RX ring (whole stereo frames)
.equ RX_TAIL, 3         ; host: 16-bit words taken from RX ring
.equ RX_LOST, 4         ; thread: whole stereo frames dropped because RX ring was full
.equ TX_UNDER, 5        ; thread: whole stereo frames of silence sent on TX underrun
.equ TXC_L, 6           ; TXC word for left channel (WS=0)
.equ TXC_R, 7           ; TXC word for right channel (WS=1)
.equ CTRL_ON, 8         ; CTRL word to re-enable line unit after reset
.equ RX_DROP, 9         ; thread: words left to drop in current overflowed stereo frame
.equ TX_RING, 64
.equ TX_SIZE, 64
.equ RX_RING, 128
.equ RX_SIZE, 128
.equ FRAME_WORDS, 4     ; 4 for 32-bit slots, 2 for 16-bit slots
.equ WS_BIT, 2          ; bit of word count selecting right channel (2 for 32-bit, 1 for 16-bit)

; r0 silence words left in current underrun frame, r3 RX_SIZE (also RX_RING base bit),
; r4 TX_TAIL, r5 RX_HEAD (working pointer), r6 cached RX_TAIL + RX_SIZE, r7 TXC_L.
        ldi   r0, 0
        st    r0, LU.CTRL       ; reset eFPGA and shifters (cleanly recovers from RUN 0 -> 1)
        st    r0, [RX_DROP]
        ld    r1, LU.RXD        ; clear any stale RXF
        ld    r1, [CTRL_ON]
        st    r1, LU.CTRL
        ldi   r3, RX_SIZE
        ld    r4, [TX_TAIL]
        mov   r1, r4
        andi  r1, FRAME_WORDS - 1
        bz    tx_aligned
        addi  r4, FRAME_WORDS   ; finish skipping partial frame after RUN 0 -> 1
        sub   r4, r1
        st    r4, [TX_TAIL]
tx_aligned:
        ld    r5, [RX_HEAD]     ; always a multiple of FRAME_WORDS
        mov   r6, r5
        ld    r7, [TXC_L]

loop:   teste LU.RXF
        bz    send
        ld    r1, LU.RXD
        cmp   r5, r6
        bz    rx_check
keep:   own   r2, r5
        or    r2, r3
        st    r1, [r2]
        addi  r5, 1
        tsti  r5, FRAME_WORDS - 1
        bnz   send
        st    r5, [RX_HEAD]

send:   ld    r1, LU.STAT
        tsti  r1, 2             ; transmit buffer full
        bnz   loop
        or    r0, r0
        bnz   silence
        ld    r1, [TX_HEAD]
        cmp   r1, r4
        bz    under
        mov   r1, r4
        andi  r1, TX_SIZE - 1
        addi  r1, TX_RING
        own   r1, r1
        ld    r2, [r1]
        tsti  r4, WS_BIT
        bz    emit_l
        mov   r1, r7
        addi  r1, 16            ; tag[0] = 1 for right channel (WS=1)
        st    r1, LU.TXC
        jmp   emit_d
emit_l: st    r7, LU.TXC
emit_d: st    r2, LU.TXD
        addi  r4, 1
        st    r4, [TX_TAIL]
        jmp   loop

under:  ldi   r0, FRAME_WORDS - 1
        ldi   r2, 0
        st    r7, LU.TXC        ; word 0 of underrun frame is always left
        st    r2, LU.TXD
        ld    r1, [TX_UNDER]
        addi  r1, 1
        st    r1, [TX_UNDER]
        jmp   loop

silence:
        ldi   r2, 0
        cmpi  r0, 3             ; r0=3 is left word 1 (32-bit); r0=2,1 are right
        bz    sil_l
        mov   r1, r7
        addi  r1, 16
        st    r1, LU.TXC
        jmp   sil_d
sil_l:  st    r7, LU.TXC
sil_d:  st    r2, LU.TXD
        addi  r0, -1
        jmp   loop

rx_check:
        ld    r2, [RX_DROP]
        or    r2, r2
        bnz   dropping
        ld    r6, [RX_TAIL]
        add   r6, r3
        cmp   r5, r6
        bnz   keep
        ldi   r2, FRAME_WORDS - 1
        st    r2, [RX_DROP]
        ld    r2, [RX_LOST]
        addi  r2, 1
        st    r2, [RX_LOST]
        jmp   send

dropping:
        addi  r2, -1
        st    r2, [RX_DROP]
        jmp   send
