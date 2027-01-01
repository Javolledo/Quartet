; TDM audio, 4 or 8 channels of 16 bits, both directions, for both ends of the bus. The line unit drives the clocks
; (examples/i2s/i2s_controller.v, where TXC.tag[0] is the frame sync) or follows them (tdm.v).
;
; For each word that has come in, the word of two places later is queued. The rings hold whole frames, so the loop of
; a word is 12 instructions with no test, and the rings are looked at once per frame: when the receive ring is full the
; frame goes to a scratch area, and when the transmit ring is empty the words come from a word that holds 0.
.equ TX_HEAD, 0         ; host: words put in the transmit ring (whole frames)
.equ TX_TAIL, 1         ; thread: words taken
.equ RX_HEAD, 2         ; thread: words put in the receive ring (whole frames)
.equ RX_TAIL, 3         ; host: words taken
.equ RX_LOST, 4         ; thread: frames dropped
.equ TX_UNDER, 5        ; thread: frames of zeros sent
.equ TXC_BASE, 6        ; with the tag of the divider of i2s_controller.v
.equ TXC_STEP, 7        ; 0, or the bits of the tag that change with each word
.equ RESYNCS, 8         ; thread: times that the frame sync was in another place
.equ CHANNELS, 9
.equ FOLLOW, 10         ; 1: the clocks come from outside
.equ CTRL_ON, 11
.equ TX_NEXT, 12        ; TX_TAIL once the frame that is going out has gone
.equ DROP, 13
.equ NIL, 16           ; a word that stays 0
.equ SCRATCH, 24        ; 8 words
.equ TX_RING, 64        ; 64 words
.equ RX_RING, 128       ; 128 words

; r0 word, r1 count, r2 where the next word that comes goes, r3 TXC, r4 where the next word to send is,
; r6 TXC_STEP, r7 1, or 0 in a frame of zeros. r5 is the return address.
start:  ldi   r0, 0
        st    r0, LU.CTRL               ; the eFPGA, the shifters and the buffer are empty
        ld    r0, LU.RXD
        teste LU.EV0 | LU.RXF | LU.TXE
        ld    r0, [CTRL_ON]
        st    r0, LU.CTRL
        ld    r3, [TXC_BASE]
        ld    r6, [TXC_STEP]
        call  txnext                    ; the first two words: one is shifted at once, one waits in the buffer
        st    r3, LU.TXC
        xor   r3, r6
        ld    r0, [r4]
        add   r4, r7
        st    r0, LU.TXD
        addi  r3, -16                   ; no frame sync on the others
        st    r3, LU.TXC
        xor   r3, r6
        ld    r0, [r4]
        add   r4, r7
        st    r0, LU.TXD
        call  rxnext

frame:  ld    r1, [CHANNELS]
        addi  r1, -2
most:   call  word                      ; all channels but the last two; sends channels 2 and up
        djnz  r1, most
        call  txnext
        call  word                      ; sends channel 0 of the next frame, with the frame sync
        addi  r3, -16
        ld    r0, [FOLLOW]
        cmpi  r0, 0
        bz    send1
        teste LU.EV0                    ; no frame sync since the end of the frame before
        bnz   again
send1:  call  word                      ; sends channel 1
        ld    r0, [FOLLOW]
        cmpi  r0, 0
        bz    whole
        ld    r0, LU.STAT               ; the last word of the frame has all its bits
        swap  r0, r0
        andi  r0, 0xF0
        cmpi  r0, 0xF0
        bnz   again
        teste LU.EV0                    ; and the frame sync came with it
        bz    again
whole:  ld    r0, [DROP]
        cmpi  r0, 0
        bnz   dropped
        ld    r0, [RX_HEAD]
        ld    r1, [CHANNELS]
        add   r0, r1
        st    r0, [RX_HEAD]
dropped:
        call  rxnext
        jmp   frame

word:   waite LU.RXF
        ld    r0, LU.RXD
        st    r0, [r2]
        addi  r2, 1
        st    r3, LU.TXC
        xor   r3, r6
        ld    r0, [r4]
        add   r4, r7
        st    r0, LU.TXD
        ret

; r4 and r7 for the next frame to send; TXC with the frame sync
txnext: ld    r0, [TX_NEXT]
        st    r0, [TX_TAIL]
        ld    r1, [TX_HEAD]
        sub   r1, r0
        ld    r4, [CHANNELS]
        cmp   r1, r4
        bn    empty                     ; fewer than a frame
        add   r4, r0
        st    r4, [TX_NEXT]
        andi  r0, 63
        addi  r0, TX_RING
        own   r4, r0
        ldi   r7, 1
        addi  r3, 16                    ; tag[0]: the frame sync
        ret
empty:  ld    r1, [TX_UNDER]
        addi  r1, 1
        st    r1, [TX_UNDER]
        ldi   r4, NIL
        own   r4, r4
        ldi   r7, 0
        addi  r3, 16
        ret

; r2 for the next frame that comes
rxnext: ld    r0, [RX_HEAD]
        ld    r1, [RX_TAIL]
        mov   r2, r0
        sub   r2, r1
        ld    r1, [CHANNELS]
        add   r2, r1
        cmpi  r2, 129
        bn    room
        ld    r1, [RX_LOST]
        addi  r1, 1
        st    r1, [RX_LOST]
        ldi   r1, 1
        st    r1, [DROP]
        ldi   r2, SCRATCH
        own   r2, r2
        ret
room:   ldi   r1, 0
        st    r1, [DROP]
        andi  r0, 127
        ldi   r1, RX_RING
        or    r0, r1
        own   r2, r0
        ret

again:  ld    r0, [RESYNCS]
        addi  r0, 1
        st    r0, [RESYNCS]
        jmp   start
