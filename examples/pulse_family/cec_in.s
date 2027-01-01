; HDMI CEC, the follower: reads every message of the line and acknowledges those for its addresses. A ring gets one
; word for each byte: bit 0 the EOM bit, 8:1 the byte, 14 that somebody acknowledged it, 15 that it is the first one.
; A message that breaks off has no EOM bit.
.pin   LINE, uio0
.equ HEAD, 0            ; thread: words put in the ring. Nobody looks whether it is full
.equ ADDRESSES, 1       ; bit n: it acknowledges what is for address n. Never bit 15, the broadcast
.equ SHORTEST, 2        ; an eighth of the shortest start: 3.45 ms low
.equ WIDTH, 3           ; from there to the longest one, 3.99 ms: 3.9 and a slow rise
.equ SAMPLE, 4          ; half of 1.05 ms, where a bit is read. An acknowledge bit is low for three times this
.equ LIMIT, 5           ; a quarter of 1.7 ms, the longest time from there to the next bit
.equ RING_HALF, 0x80
.equ FIRST_HIGH, 0x80
.equ TAKEN_HIGH, 0x40

; r0 bit 0: the message is for us, r1 bits left, r2 mark FIRST or 0, r3 byte, r4 HEAD
        ld r4, [HEAD]
start:  waitp LINE, 1
        waitp LINE, 0
        ld r6, [SHORTEST]
        sync r6
        ldi r1, 8
early:  waitp LINE, 1, to
        bnz start
        waitt r6
        djnz r1, early
        ld r6, [WIDTH]
        sync r6
        waitp LINE, 1, to
        bz start
        ldi r2, 0
        ldih r2, FIRST_HIGH
byte:   ldi r1, 9
        ldi r3, 0
bit:    call fall
        waitt r6
        waitt r6
        add r3, r3
        tstp LINE, 1
        bz zero
        addi r3, 1
zero:   djnz r1, bit
        or r2, r2
        bz answer
        mov r6, r3              ; the first byte says for whom the message is
        shr r6, r6
        andi r6, 15
        addi r6, 1
        ld r0, [ADDRESSES]
        jmp turn
shift:  shr r0, r0
turn:   djnz r6, shift

answer: call fall               ; the acknowledge bit
        tsti r0, 1
        bz other
        lo LINE
other:  waitt r6
        waitt r6
        or r3, r2
        ldi r2, 0
        tstp LINE, 0
        bz nobody
        ldih r2, TAKEN_HIGH
        or r3, r2
        ldi r2, 0
nobody: waitt r6
        z LINE
        own r5, r4
        ldi r7, RING_HALF
        or r5, r7
        st r3, [r5]
        addi r4, 1
        st r4, [HEAD]
        notify 1
        tsti r3, 1
        bz byte
        jmp start

; waits for the next falling edge, or gives the message up. The deadline is then SAMPLE after the edge
fall:   ld r6, [LIMIT]
        sync r6
        ldi r7, 4
again:  waitp LINE, 1, to
        bz more
        waitp LINE, 0, to
        bnz found
more:   waitt r6
        djnz r7, again
        jmp start
found:  ld r6, [SAMPLE]
        sync r6
        ret
