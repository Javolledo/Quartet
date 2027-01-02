; Full-duplex I2S controller (UM11732) with fractional-N SCK divider.
; The line unit generates SCK, WS, SD_OUT and samples SD_IN. This thread keeps TX and RX
; rings in its page, alternates WS via TXC.tag[0], runs a Bresenham accumulator on
; TXC.tag[3:2] for exact audio rates (0 ppm for 32, 44.1 and 48 kHz), drops whole stereo
; frames on RX overflow, and realigns on RUN 0 -> 1.
;
; The time that is short: after LU.TXE the next word has to be in LU.TXD before the word that goes out now ends,
; 160 clocks at 6.0 MHz and 168 at 5.714 MHz. In the worst turn a received word goes first. So what can wait comes
; after `st LU.TXD`: the count, the accumulator and the TXC of the next word.
.equ TX_HEAD, 0         ; host: 16-bit words put in TX ring (whole stereo frames)
.equ TX_TAIL, 1         ; thread: 16-bit words taken from TX ring
.equ RX_HEAD, 2         ; thread: 16-bit words put in RX ring (whole stereo frames)
.equ RX_TAIL, 3         ; host: 16-bit words taken from RX ring
.equ RX_LOST, 4         ; thread: whole stereo frames dropped because RX ring was full
.equ TX_UNDER, 5        ; thread: whole stereo frames of silence sent on TX underrun
.equ TXC_L, 6           ; TXC word for left channel (low stretch tier)
.equ CTRL_ON, 8         ; CTRL word to re-enable line unit after reset (includes TXSYNC)
.equ RX_DROP, 9         ; thread: words left to drop in current overflowed stereo frame
.equ FRAC_NUM, 10       ; Bresenham numerator (0 for plain integer DIV)
.equ FRAC_DEN, 11       ; Bresenham denominator
.equ FRAC_ACC, 12       ; Bresenham accumulator minus FRAC_DEN: below 0 until a word gets the next stretch tier
.equ TX_RING, 64
.equ TX_SIZE, 64
.equ RX_RING, 128
.equ RX_SIZE, 128
.equ FRAME_WORDS, 4     ; 4 for 32-bit slots, 2 for 16-bit slots
.equ WS_BIT, 2          ; bit of word count selecting right channel (2 for 32-bit, 1 for 16-bit)

; r0 silence words left in current underrun frame, r3 RX_SIZE (also RX_RING base bit),
; r4 TX_TAIL (in a frame of silence it counts on, and then goes back), r5 RX_HEAD (working pointer),
; r6 cached RX_TAIL + RX_SIZE, r7 TXC_L.
        ldi   r0, 0
        st    r0, LU.CTRL       ; reset eFPGA and shifters (cleanly recovers from RUN 0 -> 1)
        st    r0, [RX_DROP]
        ld    r2, [FRAC_NUM]    ; the first word has the low tier
        ld    r1, [FRAC_DEN]
        sub   r2, r1
        st    r2, [FRAC_ACC]
        ld    r1, LU.RXD        ; the word of before, if nobody read it
        teste LU.TXE | LU.RXF   ; and the flags of before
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
        st    r7, LU.TXC        ; the first word is a left one
        jmp   fill              ; the buffer is empty, and no TXE says it

; Refresh RX_TAIL only when both TX and RX have nothing to do; then check TX first.
idle:   ld    r1, [RX_DROP]
        or    r1, r1
        bnz   send
        ld    r6, [RX_TAIL]
        add   r6, r3

send:   teste LU.TXE            ; the transmit buffer became free
        bz    rx
fill:   or    r0, r0
        bnz   silence
        ld    r1, [TX_HEAD]
        cmp   r1, r4
        bz    under
        mov   r1, r4
        andi  r1, TX_SIZE - 1
        addi  r1, TX_RING
        own   r1, r1
        ld    r2, [r1]
        st    r2, LU.TXD        ; with the TXC that was written after the word before
        addi  r4, 1
        st    r4, [TX_TAIL]

; TXC of the next word. Without a fraction FRAC_NUM is 0, and the accumulator stays below 0.
next:   ld    r1, [FRAC_NUM]
        ld    r2, [FRAC_ACC]
        add   r2, r1
        bnn   tier
        st    r2, [FRAC_ACC]
        mov   r1, r7
channel:
        tsti  r4, WS_BIT
        bz    emit
        addi  r1, 16            ; tag[0] = 1 for right channel (WS=1)
emit:   st    r1, LU.TXC

rx:     teste LU.RXF
        bz    idle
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
        jmp   send

tier:   ld    r1, [FRAC_DEN]
        sub   r2, r1
        st    r2, [FRAC_ACC]
        mov   r1, r7
        addi  r1, 64            ; next stretch tier (tag[3:2] + 1)
        jmp   channel

; The ring is empty: a whole frame of silence. r0 counts its words.
under:  ldi   r0, FRAME_WORDS
        ld    r1, [TX_UNDER]
        addi  r1, 1
        st    r1, [TX_UNDER]
silence:
        ldi   r2, 0
        st    r2, LU.TXD
        addi  r4, 1             ; only for the channel of the next word
        addi  r0, -1
        bnz   next
        addi  r4, -FRAME_WORDS
        jmp   next

rx_check:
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
