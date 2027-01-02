; Sends a message as pulses whose lengths are in a table: a list of steps, then bits, then another list, then a gap.
; A step is one word: bit 15 is the level, the rest is its length in units of 2 * TIMES clocks. A bit of the message
; is two steps, BIT0 or BIT1. Every edge comes in its exact clock.
.pin   LINE, uio0
.equ BIT0, 0            ; the two steps of a 0
.equ BIT1, 2             ; the two steps of a 1
.equ TIMES, 4           ; how many times each step lasts its length
.equ DATA, 5            ; address of the bits, the first one in the highest place of its word
.equ WORDS, 6           ; words of bits, 0 for none
.equ FIRST, 7           ; bits in the first word, 1 to 16. The others have 16
.equ HEAD_N, 8          ; steps before the bits
.equ TAIL_N, 9          ; steps after them
.equ GAP, 10            ; then the line keeps its level for GAP_N times GAP clocks
.equ GAP_N, 11
.equ REPEAT, 12         ; how many times the message goes out, 0 for ever
.equ DONE, 13           ; thread: messages finished
.equ HEAD, 16
.equ TAIL, 40
.equ LEAD, 400          ; clocks from the order to the first edge. Two threads with one order start together

        teste MAIL1             ; drop any old stop request from before a stop
wait:   waite MAIL0             ;! old MAIL0: host or partner order given before start must run (pulse_family.py:47)
        li r0, LEAD
        sync r0
        ld r5, [REPEAT]
        st r5, [15]
message:
        ld r0, [HEAD_N]
        ldi r3, HEAD
        call steps
        ld r0, [WORDS]
        or r0, r0
        bz after
        ld r2, [FIRST]
        ld r3, [DATA]
        ld r4, [TIMES]
        ld r1, [r3]
        or r1, r1               ; n = the first bit
        jmp bit

; r0 words left, r1 bits, r2 bits left in r1, r3 address, r4 TIMES. 19 instructions at most from bit to bit
one:    ld r6, [BIT1]
        out LINE, msb, t
        mov r7, r4
ones:   waitt r6
        djnz r7, ones
        ld r6, [BIT1+1]
        jmp second
hold:   mov r7, r4
held:   waitt r6
        djnz r7, held
bit:    bn one
        ld r6, [BIT0]
        out LINE, msb, t
        mov r7, r4
zero:   waitt r6
        djnz r7, zero
        ld r6, [BIT0+1]
second: out LINE, msb, t        ; r6 is now twice the length, without the level
        add r1, r1              ; n = the next bit
        djnz r2, hold
        ldi r2, 16
        addi r3, 1
        ld r1, [r3]
        or r1, r1
        djnz r0, hold
last:   waitt r6
        djnz r4, last

after:  ld r0, [TAIL_N]
        ldi r3, TAIL
        call steps
        ld r0, [GAP_N]
        ld r6, [GAP]
        or r0, r0
        bz again
gap:    waitt r6
        djnz r0, gap
again:  teste MAIL1             ; the host wants the end of a message that repeats
        bnz stop
        ld r0, [15]
        or r0, r0
        bz message
        addi r0, -1
        st r0, [15]
        bnz message
stop:   waitt r0                ; the end of the last step
        ld r0, [DONE]
        addi r0, 1
        st r0, [DONE]
        notify 1
        jmp wait

; r0 steps from word r3 of the page
steps:  or r0, r0
        bz none
        own r3, r3
step:   ld r6, [r3]
        out LINE, msb, t
        ld r7, [TIMES]
long:   waitt r6
        djnz r7, long
        addi r3, 1
        djnz r0, step
none:   ret
