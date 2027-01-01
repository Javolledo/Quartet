; S/PDIF transmitter. One thread, with spdif_tx.v in its line unit.
; A subframe is three words for the line unit: the preamble (8 UI, as changes of the line), slots 4-15 and slots 16-31.
; The host puts samples in the ring, four words per frame: left slots 4-15, left slots 16-29, and the same for the right.
; C and P are made here. Without a frame in the ring it sends silence with V = 1, so the receiver keeps its clock.

.equ TX_HEAD, 0         ; host: words put in the ring, 4 per frame
.equ TX_TAIL, 1         ; thread: words taken
.equ UNDER, 2           ; frames of silence sent because the ring was empty
.equ CTRL_ON, 3
.equ TXC_P, 4           ; TXC of the three words
.equ TXC_1, 5
.equ TXC_2, 6
.equ PRE_B, 7           ; preambles as changes of the line
.equ PRE_M, 8
.equ PRE_W, 9
.equ TXC_0, 10          ; TXC of the word at the start, without MORE
.equ CS, 16             ; channel status: 12 words, bit of frame 0 in bit 0 of word 0
.equ RING, 128          ; 128 words = 32 frames
.equ FRAMES, 192        ; in a block

; r0 r1 the two words of a subframe, r2 work, r3 address of the frame in the ring, r4 TX_TAIL, r5 frame in the block,
; r6 channel status bits, the next one in bit 0, r7 0x4000
        ldi   r0, 0
        st    r0, LU.CTRL
        ld    r0, [CTRL_ON]
        st    r0, LU.CTRL
        teste LU.TXE
        ld    r4, [TX_TAIL]
        li    r2, 0xFFFC
        and   r4, r2
        li    r7, 0x4000
        ldi   r5, 0
        ld    r2, [TXC_0]           ; one word that changes nothing. From here on, each wait for TXE is for the word
        st    r2, LU.TXC            ; written before the last one, so the next subframe is ready long before its turn
        ldi   r2, 0
        st    r2, LU.TXD

frame:  mov   r2, r5
        andi  r2, 15
        bnz   same
        mov   r2, r5
        ror4  r2, r2
        andi  r2, 15
        addi  r2, CS
        own   r2, r2
        ld    r6, [r2]

same:   ld    r2, [TX_HEAD]
        cmp   r2, r4
        bz    empty
        mov   r3, r4
        andi  r3, 127
        addi  r3, -128              ; own takes the low byte: this adds RING
        own   r3, r3
        ld    r0, [r3]
        ld    r1, [r3+1]
        jmp   left
empty:  ld    r2, [UNDER]
        addi  r2, 1
        st    r2, [UNDER]
        ldi   r3, 0                 ; no frame
        ldi   r0, 0
        ldi   r1, 0
        ldih  r1, 0x10              ; V = 1

left:   tsti  r6, 1
        bz    left_p
        add   r1, r7                ; C, slot 30
left_p: mov   r2, r0
        xor   r2, r1
        par   r2, r2
        bz    left_pre
        add   r1, r7                ; P, slot 31: 0x8000 in two steps
        add   r1, r7
left_pre:
        waite LU.TXE
        ld    r2, [TXC_P]
        st    r2, LU.TXC
        cmpi  r5, 0
        bz    block
        ld    r2, [PRE_M]
        jmp   pre_l
block:  ld    r2, [PRE_B]
pre_l:  st    r2, LU.TXD
        waite LU.TXE                ; it has started. The next word has its 8 UI to arrive
        ld    r2, [TXC_1]
        st    r2, LU.TXC
        st    r0, LU.TXD
        waite LU.TXE
        ld    r2, [TXC_2]
        st    r2, LU.TXC
        st    r1, LU.TXD

        cmpi  r3, 0                 ; the right subframe
        bz    no_r
        ld    r0, [r3+2]
        ld    r1, [r3+3]
        jmp   right
no_r:   ldi   r0, 0
        ldi   r1, 0
        ldih  r1, 0x10
right:  tsti  r6, 1
        bz    right_p
        add   r1, r7
right_p:
        mov   r2, r0
        xor   r2, r1
        par   r2, r2
        bz    right_pre
        add   r1, r7
        add   r1, r7
right_pre:
        waite LU.TXE
        ld    r2, [TXC_P]
        st    r2, LU.TXC
        ld    r2, [PRE_W]
        st    r2, LU.TXD
        waite LU.TXE
        ld    r2, [TXC_1]
        st    r2, LU.TXC
        st    r0, LU.TXD
        waite LU.TXE
        ld    r2, [TXC_2]
        st    r2, LU.TXC
        st    r1, LU.TXD

        cmpi  r3, 0
        bz    kept
        addi  r4, 4
        st    r4, [TX_TAIL]         ; the four words are in the line unit or in registers
kept:   shr   r6, r6
        addi  r5, 1
        cmpi  r5, FRAMES
        bnz   frame
        ldi   r5, 0
        jmp   frame
