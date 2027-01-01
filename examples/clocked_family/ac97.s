; The controller of an AC-link, with ac97.v: 16 words of 16 bits in each frame, both directions, at 12.288 MHz. A
; word lasts 19 instructions, of which the loop of a word takes 10, so the work of a frame is done in four halves of
; less than 16 instructions after four of the words. The host uses the rings as with tdm.s: word 0 of a frame carries
; SYNC and the next 15 the bits 0 to 239.
.equ TX_HEAD, 0         ; host: words put in the transmit ring (whole frames)
.equ TX_TAIL, 1         ; thread: words that are free again
.equ RX_HEAD, 2         ; thread: words put in the receive ring (whole frames)
.equ RX_TAIL, 3         ; host: words taken
.equ RX_LOST, 4         ; thread: frames dropped
.equ TX_UNDER, 5        ; thread: frames of zeros sent
.equ TXC_BASE, 6
.equ CTRL_ON, 11
.equ TX_CUR, 12         ; where the frame that is going out starts
.equ TX_NEXT, 13        ; and where the next one does
.equ PTR, 14            ; of the next frame to send, and its step of 1 or 0
.equ INC, 15
.equ NIL, 16            ; a word that stays 0
.equ KEEP, 17           ; 16, or 0 for a frame that is dropped; of this frame and of the next
.equ KEEP_NEXT, 18
.equ RX_NEXT, 19        ; where the next frame that comes goes
.equ SCRATCH, 32        ; 16 words
.equ TX_RING, 64        ; 64 words
.equ RX_RING, 128       ; 128 words

; r0 word, r2 where the word that comes goes, r3 TXC, r4 where the next word to send is, r7 its step; r1 and r6
; carry a value from one half to the other.
start:  ldi   r0, 0
        st    r0, LU.CTRL
        ld    r0, LU.RXD
        teste LU.EV0 | LU.RXF | LU.TXE
        ld    r0, [CTRL_ON]
        st    r0, LU.CTRL
        ld    r3, [TXC_BASE]
        call  txa
        call  txb
        ld    r4, [PTR]
        ld    r7, [INC]
        addi  r3, 16                    ; tag[0]: SYNC
        st    r3, LU.TXC
        addi  r3, -16
        ld    r0, [r4]
        add   r4, r7
        st    r0, LU.TXD
        st    r3, LU.TXC
        ld    r0, [r4]
        add   r4, r7
        st    r0, LU.TXD
        ldi   r2, RX_RING
        own   r2, r2

frame:  ldi   r1, 8
most:   call  word
        djnz  r1, most
        call  word
        call  txa
        call  word
        call  txb
        call  word
        call  rxa
        call  word
        call  rxb
        call  word
        call  word
        ld    r4, [PTR]
        ld    r7, [INC]
        addi  r3, 16
        call  word                      ; queues word 0 of the next frame
        addi  r3, -16
        call  word                      ; and word 1
        ld    r0, [RX_HEAD]
        ld    r1, [KEEP]
        add   r0, r1
        st    r0, [RX_HEAD]
        ld    r2, [RX_NEXT]
        ld    r0, [KEEP_NEXT]
        st    r0, [KEEP]
        jmp   frame

word:   waite LU.RXF
        ld    r0, LU.RXD
        st    r0, [r2]
        addi  r2, 1
        st    r3, LU.TXC
        ld    r0, [r4]
        add   r4, r7
        st    r0, LU.TXD
        ret

; the words of the frame before are free; r6 where the next frame starts, r1 the words that the host has put from there
txa:    ld    r6, [TX_CUR]
        st    r6, [TX_TAIL]
        ld    r6, [TX_NEXT]
        st    r6, [TX_CUR]
        ld    r1, [TX_HEAD]
        sub   r1, r6
        ret

txb:    cmpi  r1, 16
        bn    empty
        mov   r1, r6
        addi  r1, 16
        st    r1, [TX_NEXT]
        andi  r6, 63
        addi  r6, TX_RING
        ldi   r1, 1
        jmp   chosen
empty:  ld    r1, [TX_UNDER]
        addi  r1, 1
        st    r1, [TX_UNDER]
        ldi   r6, NIL
        ldi   r1, 0
chosen: own   r6, r6
        st    r6, [PTR]
        st    r1, [INC]
        ret

; r6 the receive head after this frame, r1 the tail
rxa:    ld    r6, [RX_HEAD]
        ld    r1, [KEEP]
        add   r6, r1
        ld    r1, [RX_TAIL]
        ret

rxb:    mov   r0, r6
        sub   r0, r1
        cmpi  r0, 113                   ; room for 16 words more
        bn    room
        ld    r1, [RX_LOST]
        addi  r1, 1
        st    r1, [RX_LOST]
        ldi   r6, SCRATCH
        ldi   r1, 0
        jmp   place
room:   andi  r6, 127
        ldi   r1, RX_RING
        or    r6, r1
        ldi   r1, 16
place:  own   r6, r6
        st    r6, [RX_NEXT]
        st    r1, [KEEP_NEXT]
        ret
