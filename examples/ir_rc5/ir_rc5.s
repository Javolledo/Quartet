; RC-5 sender and receiver at the same time. The line unit gives one bit for each cycle of the carrier, 32 for half a
; bit of RC-5. Received: this thread measures how long the input stays active and idle, and puts whole frames in a
; ring. Sent: it takes frames from another ring, each with the silence after it, so that the computer can be late.
.equ TX_HEAD, 0         ; host: frames put in the transmit ring
.equ TX_TAIL, 1         ; thread: frames that have left completely
.equ RX_HEAD, 2         ; thread: frames put in the receive ring
.equ RX_TAIL, 3         ; host: frames taken from it
.equ LOST, 4            ; thread: good frames dropped because the ring was full
.equ REJECTED, 5        ; thread: signals that were not a frame
.equ STEP, 6            ; thread: words of the frame being sent that are still to go, with its silence. 0: none
.equ WORDS, 7           ; host: words of 16 half bits from the start of a frame to the next
.equ TXC, 8             ; host: 16 bits, and the polarity of the input in the tag
.equ HALVES, 9          ; thread: half bits seen of the frame that is being received
.equ CODE, 10           ; thread: its bits
.equ FIRST, 11          ; thread: the first half of the present bit
.equ STATE, 12          ; thread: BUSY, BAD
.equ TX_RING, 64        ; two words for each frame
.equ TX_SIZE, 32
.equ RX_RING, 128
.equ RX_SIZE, 64

.equ CTRL_ON, 0x0F83    ; TXEN, RXEN, FABEN, words of 16
.equ MORE, 0x0400
.equ BUSY, 1
.equ BAD, 2
; in cycles of 27.8 us. ST AN4834, table 1: half a bit is 640 to 1140 us, a whole one 1340 to 2220 us
.equ FILTER, 5          ; the input has changed when so many in a row say so: anything shorter is noise
.equ HALF_MIN, 22
.equ HALF_MAX, 43
.equ FULL_MIN, 47
.equ FULL_MAX, 81
.equ LIMIT, FULL_MAX+1  ; no frame stays still for so long: it has ended
.equ ALL_HALVES, 27     ; 14 bits, without the first half of the first one, which looks like the silence before it

; r1 samples left in osr, r2 level of the input after the filter (1 active), r3 time since it changed, up to LIMIT,
; r4 samples in a row that say otherwise. r0, r5, r7 free
        ldi r0, 0
        st r0, LU.CTRL          ; started again in the middle of a frame: both directions drop it
        st r0, [STATE]
        mov r2, r0
        mov r4, r0
        ldi r3, LIMIT
        ld r0, LU.RXD
        teste LU.RXF|LU.TXE
        li r0, CTRL_ON
        st r0, LU.CTRL
        ld r0, [WORDS]          ; a frame that was cut is sent again, after a silence
        addi r0, -4
        ld r7, [STEP]
        cmp r7, r0
        bn loop                 ; n: it was already in its silence
        st r0, [STEP]
        cmpi r7, 0
        bnz loop
        st r7, [STEP]

loop:   teste LU.RXF
        bz send
        ld osr, LU.RXD
        ldi r1, 16
sample: cmpi r3, LIMIT
        bz still
        addi r3, 1
still:  mov r0, osr
        shr osr, osr
        xor r0, r2
        tsti r0, 1
        bz same
        addi r4, 1
        cmpi r4, FILTER
        bz change
        jmp time
same:   ldi r4, 0
time:   cmpi r3, LIMIT
        bz silence
next:   djnz r1, sample

; The next word to send: two with the frame and then zeros
send:   ld r0, LU.STAT
        tsti r0, 2              ; the transmit buffer is full
        bnz loop
        ld r5, [STEP]
        cmpi r5, 0
        bnz going
        ld r0, [TX_HEAD]
        ld r7, [TX_TAIL]
        cmp r0, r7
        bz loop
        ld r5, [WORDS]
going:  ld r0, [WORDS]
        sub r0, r5              ; 0 and 1: words of the frame
        cmpi r0, 2
        bn frame
        cmpi r0, 3
        bnz quiet
        ld r7, [TX_TAIL]        ; there was room for this word, so the last one of the frame has left
        addi r7, 1
        st r7, [TX_TAIL]
quiet:  ldi r7, 0
        jmp give
frame:  ld r7, [TX_TAIL]
        andi r7, TX_SIZE-1
        add r7, r7
        add r7, r0
        addi r7, TX_RING
        own r0, r7
        ld r7, [r0]
give:   addi r5, -1
        st r5, [STEP]
        ld r0, [TXC]
        cmpi r5, 0
        bz last
        li r5, MORE
        or r0, r5
last:   st r0, LU.TXC
        st r7, LU.TXD
        jmp loop

; The input has changed. r3 is how long it had level r2
change: ldi r4, 0
        ld r0, [STATE]
        cmpi r0, 0
        bnz inside
        st r0, [HALVES]         ; the first burst after a silence
        st r0, [CODE]
        ldi r0, BUSY
        st r0, [STATE]
        jmp turn
inside: cmpi r3, HALF_MIN
        bn wrong
        cmpi r3, HALF_MAX+1
        bn one
        cmpi r3, FULL_MIN
        bn wrong
        cmpi r3, FULL_MAX+1
        bnn wrong
        call half
one:    call half
        jmp turn
wrong:  ldi r0, BUSY|BAD
        st r0, [STATE]
turn:   ldi r0, 1
        xor r2, r0
        ldi r3, 0
        jmp next

; Nothing has changed for LIMIT cycles
silence:
        ld r0, [STATE]
        cmpi r0, 0
        bz next
        cmpi r2, 0
        bz ended
        ldi r0, BUSY|BAD        ; no burst is so long
        st r0, [STATE]
        jmp next
ended:  ld r0, [HALVES]
        cmpi r0, ALL_HALVES-1
        bnz count
        call half               ; the last bit is 0: its second half looks like the silence
count:  ld r0, [HALVES]
        ld r5, [STATE]
        ldi r7, 0
        st r7, [STATE]
        cmpi r0, ALL_HALVES
        bnz reject
        cmpi r5, BUSY
        bnz reject
        ld r0, [RX_HEAD]
        ld r7, [RX_TAIL]
        ldi r5, RX_SIZE
        add r7, r5
        cmp r0, r7
        bz full
        mov r7, r0
        andi r7, RX_SIZE-1
        addi r7, 64             ; RX_RING does not fit in one addi
        addi r7, RX_RING-64
        own r5, r7
        ld r7, [CODE]
        st r7, [r5]
        addi r0, 1
        st r0, [RX_HEAD]
        jmp next
full:   ld r0, [LOST]
        addi r0, 1
        st r0, [LOST]
        jmp next
reject: ld r0, [REJECTED]
        addi r0, 1
        st r0, [REJECTED]
        jmp next

; One half bit with level r2
half:   ld r0, [HALVES]
        addi r0, 1
        st r0, [HALVES]
        cmpi r0, ALL_HALVES+1
        bz bad                  ; too long
        tsti r0, 1
        bnz second
        st r2, [FIRST]
        ret
second: ld r7, [CODE]
        add r7, r7
        or r7, r2               ; a 1 has its burst in the second half
        st r7, [CODE]
        cmpi r0, 1
        bz fine                 ; nobody has seen the first half of the first bit
        ld r0, [FIRST]
        cmp r0, r2
        bnz fine
bad:    ldi r0, BUSY|BAD        ; both halves the same
        st r0, [STATE]
fine:   ret
