; Receives messages on a wire on which lengths are bits, in one of three ways (MODE):
; 0, the time between two edges is looked up in a table, one for the time low and one for the time high. What is not in
;    the table spoils the message. A table is a list of classes of two words, in the order of their lengths:
;    clocks from the end of the class before to the end of this one (0: no end), and what it means (see NUMBER).
; 1, a rising edge of LINE, and SAMPLE clocks later the level of DATA is the bit.
; 2, the line unit takes the bits, with led.v: words of 16, and EV0 when the message is over.
; Messages go to a ring of slots: in the first word the number of bits and two marks, then the bits, the first one in
; the highest place of its word. The last word, if not full, has its bits in the low places.
.pin   LINE, uio1
.pin   DATA, uio1
.equ HEAD, 0            ; thread: messages put in the ring
.equ TAIL, 1            ; host: messages taken from it
.equ LOST, 2            ; thread: messages dropped because the ring was full
.equ MODE, 3
.equ LOW, 4             ; address of the table for the time low
.equ HIGH, 5
.equ SAMPLE, 6          ; mode 1: clocks from the edge to the sample
.equ GAP, 7             ; mode 1: after GAP_N times GAP clocks without an edge the message is over
.equ GAP_N, 8
.equ BUFFER, 9          ; the first slot, the end of the last one, the words of each, how many
.equ END, 10
.equ SIZE, 11
.equ SLOTS, 12
.equ SLOT, 13           ; thread: the slot that is being filled
.equ MARKS, 14          ; thread: marks of this message
.equ LINK, 15
.equ LINK2, 16
.equ SAVE, 17
.equ UNIT, 0x0F86        ; mode 2: CTRL with FABEN, RXEN, MSB and words of 16 bits
; what a class means: this many bits, all of them equal to bit 15
.equ NUMBER, 15
.equ SPOILT, 0x10       ; the message is not good
.equ OVER, 0x20         ; the message ends here
.equ SPOILT_HIGH, 0x80  ; marks in the first word of a slot, its high byte
.equ CUT_HIGH, 0x40     ; longer than the slot. Mode 0: it goes on in the next one. Else the rest is lost

; r0 places left in r7, r1 where r7 goes, r4 words left in the slot, r7 bits
        ldi r0, 16
        ld r4, [SIZE]
        addi r4, -1
        ldi r6, 0
        st r6, [MARKS]
        call give               ; nothing yet: only makes the slot ready
        ld r6, [MODE]
        cmpi r6, 1
        bz sample
        bnn words               ; 2
        tstp LINE, 1            ; the time before the first edge means nothing
        bnz is_high
        jmp is_low

; -- mode 0: r3 class, r2 what the time that is over means ------------------------------------------------------------
high:   ld r3, [HIGH]
        ld r6, [r3]
        sync r6
        call means
up:     waitp LINE, 0, to
        bnz fell
        addi r3, 2
        ld r6, [r3]
        waitt r6
        or r6, r6
        bnz up
        ld r2, [r3+1]           ; the class without an end
        call means
is_high:
        ldi r2, 0
        waitp LINE, 0
        jmp low
fell:   ld r2, [r3+1]

low:    ld r3, [LOW]
        ld r6, [r3]
        sync r6
        call means
down:   waitp LINE, 1, to
        bnz rose
        addi r3, 2
        ld r6, [r3]
        waitt r6
        or r6, r6
        bnz down
        ld r2, [r3+1]
        call means
is_low: ldi r2, 0
        waitp LINE, 1
        jmp high
rose:   ld r2, [r3+1]
        jmp high

means:  st r5, [LINK]
        st r3, [SAVE]
        tsti r2, SPOILT
        bz count
        ldi r6, 0
        ldih r6, SPOILT_HIGH
        st r6, [MARKS]
count:  mov r6, r2
        andi r6, NUMBER
        bz meant
push:   add r7, r7
        or r2, r2
        bnn clear
        addi r7, 1
clear:  djnz r0, pushed
        st r7, [r1]
        addi r1, 1
        ldi r0, 16
        djnz r4, pushed
        st r6, [SAVE+1]
        ld r6, [MARKS]
        ldi r7, 0
        ldih r7, CUT_HIGH
        or r6, r7
        st r6, [MARKS]
        call give
        ld r6, [SAVE+1]
pushed: djnz r6, push
meant:  tsti r2, OVER
        bz known
        call give
known:  ld r3, [SAVE]
        ld r5, [LINK]
        ret

; -- mode 1: r2 GAP_N, r3 GAP, r5 gaps left, r6 SAMPLE. 14 instructions at most from edge to edge ---------------------
sample: ld r2, [GAP_N]
        ld r3, [GAP]
        ld r6, [SAMPLE]
        waitp LINE, 0
        waitp LINE, 1
        nop                     ; as long as the way from the other edges
edge:   sync r6
        waitt r3
        in DATA, msb
        mov r5, r2
        djnz r0, next
        st r7, [r1]
        addi r1, 1
        ldi r0, 16
        djnz r4, next
        ldi r4, 1               ; full: from here on the last word is written again and again
        addi r1, -1
        ldih r5, CUT_HIGH
        st r5, [MARKS]
        mov r5, r2
next:   waitp LINE, 0, to
        bz quiet
        waitp LINE, 1, to
        bnz edge
quiet:  waitt r3
        djnz r5, next
        call give
        jmp sample

; -- mode 2: r2 bits of the word minus one, r6 flags -------------------------------------------------------------------
words:  ldi r6, 0
        st r6, LU.CTRL
        ld r6, LU.RXD                   ; of before: clears rfull and LU.RXF
        teste LU.EV0
        li r6, UNIT
        st r6, LU.CTRL
word:   waite LU.RXF|LU.EV0, get        ;! old LU.RXF LU.EV0: only reached via words: which clears both (false path from give ret)
        mov r6, r7
        ldi r7, 0
        tsti r6, 2              ; RXF
        bz silent
        ld r2, LU.STAT
        ld r7, LU.RXD
        swap r2, r2
        ror4 r2, r2
        andi r2, 15
        cmpi r2, 15
        bnz part
        st r7, [r1]
        addi r1, 1
        djnz r4, silent
        ldi r4, 1               ; full, as in mode 1
        addi r1, -1
        ldi r7, 0
        ldih r7, CUT_HIGH
        st r7, [MARKS]
        jmp silent
part:   ldi r0, 15
        sub r0, r2
silent: tsti r6, 4              ; EV0
        bz word
        call give
        jmp word

; -- gives what there is to the host, and makes the next slot ready. Changes r3, r5, r6 ------------------------------
give:   st r5, [LINK2]
        ld r5, [SIZE]
        addi r5, -1
        sub r5, r4
        swap r5, r5             ; 16 bits a word
        ror4 r5, r5
        addi r5, 16
        sub r5, r0
        ld r6, [MARKS]
        or r5, r6
        bz ready                ; silence after silence
        cmpi r0, 16
        bz whole
        st r7, [r1]
whole:  ld r3, [SLOT]
        st r5, [r3]
        ld r5, [HEAD]
        addi r5, 1
        ld r6, [TAIL]
        mov r7, r5
        sub r7, r6
        ld r6, [SLOTS]
        cmp r7, r6
        bz full                 ; it would leave no slot to write in
        st r5, [HEAD]
        notify 1
        ld r6, [SIZE]
        add r3, r6
        ld r6, [END]
        cmp r3, r6
        bnz turn
        ld r3, [BUFFER]
turn:   st r3, [SLOT]
        jmp ready
full:   ld r5, [LOST]
        addi r5, 1
        st r5, [LOST]
ready:  ldi r6, 0
        st r6, [MARKS]
        ldi r7, 0
        ldi r0, 16
        ld r4, [SIZE]
        addi r4, -1
        ld r1, [SLOT]
        addi r1, 1
        ld r5, [LINK2]
        ret
