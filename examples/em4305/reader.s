; EM4305 reader: sends one command that the host left in the page, as stops of the field, and decodes the answer of the
; tag. Without a command it only listens to the default read.
.pin DEMOD, uio1        ; demodulated signal of the front end
.equ GO, 0              ; host: number of the last order
.equ DONE, 1            ; thread: number of the last one finished
.equ BITS, 2            ; host: bits of the command, 0 to listen to the default read
.equ WANTED, 3          ; host: bits to store, after the preamble if there is a command
.equ STATUS, 4          ; thread: see below
.equ GOT, 5             ; thread: bits stored
.equ SHORT, 6           ; clocks: half of a half bit, one and a half, three
.equ MIDDLE, 7
.equ LONG, 8
.equ EARLY, 9           ; clocks that the tag moves its low to high transitions ahead (Delayed ON)
.equ BIPHASE, 10        ; 0 Manchester, 1 bi-phase
.equ INVERT, 11         ; 1: DEMOD is low while the modulator of the tag is on
.equ PATIENCE, 12       ; longest wait for the answer, units of 65536 clocks
.equ DEAF, 13           ; clocks after the command in which the tag may still move DEMOD, and of rest after an answer
.equ STOP, 14           ; periods of the first field stop
.equ ONE, 15            ; periods of a 1, and of the two parts of a 0
.equ ZERO_ON, 16
.equ ZERO_OFF, 17
.equ PERIOD, 18         ; clocks of one period of the field, for the host
.equ LIMIT, 19          ; own
.equ PREVIOUS, 20
.equ HALF, 21
.equ WORD, 22
.equ FRAME, 24          ; host: the command, first bit in bit 0
.equ RESULT, 32         ; thread: the bits, the first one lowest. The last word is not shifted down

.equ OK, 0
.equ ERROR, 1           ; the tag sent its error pattern
.equ SILENCE, 2         ; no answer
.equ BROKEN, 3          ; an interval that the line code does not have

; The preamble is 00001010, the error pattern 00000001. Both begin with zeros, which are short intervals (half a bit),
; up to the first 1, which makes the first long one. How many came before tells which one it is: 6 to 8 after 4 zeros,
; 12 to 14 after 7. It depends on the code and on the level before. One more if that level ends in the pause.
.equ FOUR, 6
.equ FOUR_END, 10
.equ SEVEN, 12
.equ SEVEN_END, 16

        ldi r1, 0
        st r1, [DONE]
loop:   ld r1, [GO]
        ld r2, [DONE]
        cmp r1, r2
        bz loop
        ld r0, [BITS]
        cmpi r0, 0
        bz listen

        ldi r1, 0
        ld r2, [STOP]
        call span
        ldi r7, 0               ; number of the bit
bit:    mov r1, r7
        andi r1, 15
        bnz same
        ror4 r1, r7
        addi r1, FRAME
        own r1, r1
        ld r6, [r1]
same:   ldi r1, 0
        not r1, r1
        ld r2, [ONE]
        tsti r6, 1
        bnz last
        ld r2, [ZERO_ON]
        call span
        ldi r1, 0
        ld r2, [ZERO_OFF]
last:   call span
        shr r6, r6
        addi r7, 1
        cmp r7, r0
        bnz bit
sent:   ld r1, LU.STAT
        tsti r1, 3
        bnz sent
        ld r1, [DEAF]           ;@ r1 = 1000..32767
        sync r1
        waitt r1

listen: ld r1, SYS.TIMEH
        ld r2, [PATIENCE]
        add r1, r2
        st r1, [LIMIT]
        ldi r1, 0
        st r1, [HALF]
        st r1, [GOT]
        in DEMOD, msb
        andi r7, 1
        ld r1, [INVERT]
        xor r1, r7              ; r0 time of the last edge, r1 level since then
        now r0
settle: ld r2, SYS.TIMEH
        ld r4, [LIMIT]
        sub r2, r4
        ldi r4, SILENCE
        bnn finish
        call edge               ; the first edge only gives a time: the interval before it has no known start
        cmpi r2, 3
        bz settle
again:  ldi r3, 0               ; short intervals
search: ld r2, SYS.TIMEH
        ld r4, [LIMIT]
        sub r2, r4
        ldi r4, SILENCE
        bnn finish
        call edge
        addi r3, 1
        cmpi r2, 1
        bz search
        addi r3, -1
        cmpi r2, 2
        bnz again
        ld r4, [BITS]
        cmpi r4, 0
        bz free
        cmpi r3, FOUR
        bn again
        cmpi r3, FOUR_END
        bn preamble
        cmpi r3, SEVEN
        bn again
        ldi r4, ERROR
        cmpi r3, SEVEN_END
        bn finish
        jmp again

preamble:
        ldi r1, 1               ; a long interval ends in a 1: that gives the polarity of Manchester
        st r1, [PREVIOUS]
        mov r1, r7
        jal r6, next
        cmpi r2, 0
        bnz broken
        jal r6, next
        cmpi r2, 1
        bnz broken
        jal r6, next
        cmpi r2, 0
        bnz broken
        jmp store
free:   ldi r2, 1               ; default read: after a 1 the modulator is off
        xor r2, r1
        st r2, [PREVIOUS]

store:  ldi r3, 0
more:   ldi r4, OK
        ld r2, [WANTED]
        cmp r3, r2
        bz finish
        jal r6, next
        ld r4, [WORD]
        shr r4, r4
        cmpi r2, 0
        bz zero
        li r7, 0x8000
        or r4, r7
zero:   st r4, [WORD]
        ror4 r2, r3
        andi r2, 0xFF
        addi r2, RESULT
        own r2, r2
        st r4, [r2]
        addi r3, 1
        st r3, [GOT]
        jmp more

broken: ldi r4, BROKEN
finish: st r4, [STATUS]
        ld r1, [MIDDLE]         ; the last edge that counts may be in the middle of the last bit of the answer. The tag
        ld r2, [SHORT]          ; takes a command only after the end of that bit: half a bit more, or what Delayed ON
        sub r1, r2              ; adds to it, and DEAF to be sure
        ld r2, [EARLY]
        add r1, r2              ;@ r1 = 1000..32767
        ld r2, [DEAF]           ;@ r2 = 1000..32767
        sync r1
        waitt r2
        waitt r2
        ld r1, [GO]
        st r1, [DONE]
        jmp loop

; Sends r2 periods, with the field on if r1 is 0xFFFF, without it if 0.
span:   ldi r3, 16
        cmp r2, r3
        bnn whole
        mov r3, r2
whole:  sub r2, r3
        addi r3, 16 - 1         ; bits of the word minus one, and tag 1: field on
full:   ld r4, LU.STAT
        tsti r4, 2
        bnz full
        st r3, LU.TXC
        st r1, LU.TXD
        cmpi r2, 0
        bnz span
        ret

; The next bit, in r2. The caller is in r6. Manchester is always in the middle of a bit, bi-phase at its start, or in
; its middle with HALF: the second half of a last 0 has no end if the tag goes silent.
next:   ld r4, [HALF]
        cmpi r4, 0
        bz start
        ldi r4, 0
        st r4, [HALF]
        call edge
        cmpi r2, 1
        bnz broken
start:  call edge
        ld r4, [BIPHASE]
        cmpi r2, 2
        bz double
        cmpi r2, 1
        bnz broken
        cmpi r4, 0
        bz repeat
        st r4, [HALF]           ; bi-phase: a 0 has a transition in the middle
        ldi r2, 0
        jr r6
repeat: call edge               ; Manchester: two short ones, the same bit again
        cmpi r2, 1
        bnz broken
        ld r2, [PREVIOUS]
        jr r6
double: ldi r2, 1               ; bi-phase: a 1 has none
        cmpi r4, 0
        bz turn
        jr r6
turn:   ld r4, [PREVIOUS]       ; Manchester: the other bit
        xor r2, r4
        st r2, [PREVIOUS]
        jr r6

; Waits for an edge. r2: 1 after a short interval, 2 after a long one, 0 if it was too short, 3 if it does not come.
edge:   in DEMOD, msb
        andi r7, 1
        ld r4, [INVERT]
        xor r7, r4
        cmp r7, r1
        bnz moved
        now r2
        sub r2, r0
        ld r4, [LONG]
        cmp r2, r4
        bn edge
        ldi r2, 3
        ret
moved:  mov r1, r7
        now r4
        cmpi r1, 0
        bnz rise
        ld r2, [EARLY]          ; compare a fall with rises that came early
        sub r4, r2
rise:   mov r2, r4
        sub r2, r0
        mov r0, r4
        ld r4, [SHORT]
        cmp r2, r4
        bn short
        ld r4, [MIDDLE]
        cmp r2, r4
        ldi r2, 1
        bn known
        ldi r2, 2
known:  ret
short:  ldi r2, 0
        ret
