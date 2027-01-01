; Full-duplex I2S target (UM11732). The line unit shifts 16-bit words on SCK and realigns
; both directions on every WS edge. This thread keeps TX and RX rings in its page, checks
; WS phase on received words so any runt slot (1..70 SCK) realigns on the next whole frame,
; drops whole stereo frames on RX overflow, sends whole silence frames on TX underrun, and
; resets the line unit and ring alignment on startup (including RUN 0 -> 1 mid-frame).
.pin WS, ui4

.equ TX_HEAD, 0         ; host: 16-bit words put in TX ring (whole stereo frames)
.equ TX_TAIL, 1         ; thread: 16-bit words taken from TX ring
.equ RX_HEAD, 2         ; thread: 16-bit words put in RX ring (whole stereo frames)
.equ RX_TAIL, 3         ; host: 16-bit words taken from RX ring
.equ RX_LOST, 4         ; thread: whole stereo frames dropped because RX ring was full
.equ TX_UNDER, 5        ; thread: whole stereo frames of silence sent on TX underrun
.equ TXC_L, 6           ; TXC word for left channel (tag[0]=0, tag[1]=is_32bit)
.equ TXC_R, 7           ; TXC word for right channel (tag[0]=1, tag[1]=is_32bit)
.equ CTRL_ON, 8         ; CTRL word to re-enable line unit after reset
.equ RX_DROP, 9         ; thread: words left to drop in current overflowed stereo frame
.equ TX_RING, 64
.equ TX_SIZE, 64
.equ RX_RING, 128
.equ RX_SIZE, 128
.equ FRAME_WORDS, 4     ; words per stereo frame: 4 (32-bit slots) or 2 (16-bit slots)
.equ WS_BIT, 2          ; bit of word count selecting right channel (2 for 32-bit, 1 for 16-bit)
.equ SLOT16, 0          ; 0 for 32-bit slots, 1 for 16-bit slots

; r0 0xF000 | silence words left in underrun frame, r3 RX_SIZE (also RX_RING base bit),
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
        ld    r6, [RX_TAIL]
        add   r6, r3
        ld    r7, [TXC_L]
        ldih  r0, 0xF0          ; r0 = 0xF000 (threshold for rlen < 15 in LU.STAT)
        jmp   send

; Refresh RX_TAIL only when both TX and RX have nothing to do; then check TX first.
idle:   ld    r1, [RX_DROP]
        or    r1, r1
        bnz   send
        ld    r6, [RX_TAIL]
        add   r6, r3

send:   ld    r1, LU.STAT
        tsti  r1, 2             ; transmit buffer full
        bnz   rx
        tsti  r0, 3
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
        bnz   emit_r
        st    r7, LU.TXC
        st    r2, LU.TXD
        addi  r4, 1
        st    r4, [TX_TAIL]
        jmp   rx
emit_r: ld    r1, [TXC_R]
        st    r1, LU.TXC
        st    r2, LU.TXD
        addi  r4, 1
        st    r4, [TX_TAIL]

rx:     teste LU.RXF
        bz    idle
        cmp   r5, r6
        bz    rx_check          ; ring full or dropping whole stereo frame
        tsti  r5, 1
        bz    rx_even           ; words 0, 2 of 32-bit slot (or word 0 of 16-bit)
        ld    r2, LU.STAT       ; read rlen in bits 15:12 before RXD
        ld    r1, LU.RXD
        cmp   r2, r0            ; unsigned: STAT < 0xF000..0xF003 iff rlen < 15
        bn    short_word
rx_odd: tsti  r5, WS_BIT        ; 32-bit: word 3 -> keep_end; 16-bit: word 1 -> keep_end
        bnz   keep_end
        tstp  WS, 1 - SLOT16    ; 32-bit word 1 (L_lo) must have WS==1
        bz    resync_w0
keep:   own   r2, r5
        or    r2, r3
        st    r1, [r2]
        addi  r5, 1
        jmp   send

rx_even:
        ld    r1, LU.RXD
        tsti  r5, WS_BIT        ; 32-bit: check word 0 (WS==0), skip word 2; 16-bit: check word 0 (WS==1)
        bnz   keep
        tstp  WS, SLOT16
        bz    resync_drop
        jmp   keep

keep_end:
        own   r2, r5
        or    r2, r3
        st    r1, [r2]
        addi  r5, 1
        st    r5, [RX_HEAD]     ; publish RX_HEAD when a whole stereo frame is stored
        jmp   send

; Word 0 had wrong WS: discard it and stay at [RX_HEAD].
resync_drop:
        ld    r5, [RX_HEAD]
        jmp   send

; Word 1 of 32-bit slot had WS==0: word 0 was R_lo and this word is L_hi -> store at word 0.
resync_w0:
        ld    r5, [RX_HEAD]
        jmp   keep

under:  addi  r0, FRAME_WORDS - 1
        ldi   r2, 0
        st    r7, LU.TXC        ; word 0 of underrun frame is always left
        st    r2, LU.TXD
        ld    r1, [TX_UNDER]
        addi  r1, 1
        st    r1, [TX_UNDER]
        jmp   rx

silence:
        ldi   r2, 0
        mov   r1, r0
        andi  r1, 3
        cmpi  r1, 3             ; 3 is left word 1 (32-bit); 2,1 are right
        bz    sil_l
        ld    r1, [TXC_R]
        st    r1, LU.TXC
        jmp   sil_d
sil_l:  st    r7, LU.TXC
sil_d:  st    r2, LU.TXD
        addi  r0, -1
        jmp   rx

; Short word from rx_cut (e.g. 24-bit or 31-bit slot): left-align bits, zero-pad LSBs.
short_word:
        swap  r2, r2
        andi  r2, 0xF0
        cmpi  r2, 0x70          ; 8-bit short word (24-SCK slot): shift left by 8 in one swap
        bnz   short_loop
        swap  r1, r1
        jmp   rx_odd
short_loop:
        shl   r1, r1
        addi  r2, 16
        cmpi  r2, 0xF0
        bnz   short_loop
        jmp   rx_odd

; Drop a whole stereo frame when RX ring is full (r6 is kept fresh by idle).
rx_check:
        ld    r1, LU.RXD        ; clear RXF
        ld    r2, [RX_DROP]
        or    r2, r2
        bnz   dropping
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
