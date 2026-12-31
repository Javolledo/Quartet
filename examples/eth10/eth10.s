; 10BASE-T, full duplex. One thread, with eth10.v in its line unit.
; A word of 16 bits lasts 24 instructions in each direction. So `loop` moves the words, and everything else runs when it has
; nothing to do, in pieces from the instruction after `jal r5, loop` to the next one. `loop` reads a received word with its 5th
; instruction and writes the next one to send with its 7th, or its 11th if both come together. With the 2 that lead to the
; piece, a piece can have 11 instructions if both directions may be busy, 15 with the receiver off and 17 with nothing to send.
;
; r1 where the next received word goes. r2 next word to send. r3 words that still have to start, 0 = nothing to send.
; r4 room for received words, 0 = receiver off. r5 where the other work goes on. osr ticks until the next link pulse.

; Page of the thread
.equ REQUEST, 0             ; words of LIST, less the first one. Cleared when the last one has started
.equ HEAD, 1                ; address of the buffer that is being filled
.equ TAIL, 2                ; of the host: address of the oldest buffer that it has not read
.equ DAMAGED, 3             ; frames that were dropped
.equ LINK, 4                ; 0 when the other end was silent for LINK_LIFE pulses of ours
; Written once by the host
.equ LIST, 5                ; address of the list: TXC of the first word, and the words
.equ ROOM, 6                ; words of the longest frame, plus 1
.equ TICK, 7                ; clocks between two looks at REQUEST
.equ PULSES, 8              ; ticks between two link pulses
.equ GOOD_L, 9              ; CRC register after a good frame
.equ GOOD_H, 10
.equ C_ON, 11               ; CTRL with and without the receiver
.equ C_OFF, 12

; A buffer: address of the next one, end of its whole words or 0 when it is free, STAT at the end of the frame, words
.equ END, 1
.equ LAST, 2
.equ WORDS, 3

.equ RAW, 0x1F              ; TXC: 16 bits, and tag 0
.equ MANCHESTER, 0x0F
.equ RAW_WORDS, 6           ; at the end of the list: end of the frame and the gap of 96 bits
.equ PULSE, 1               ; one positive bit of a raw word
.equ LINK_LIFE, 6

.equ F_TXE, 1
.equ F_RXF, 2
.equ S_HUNT, 4              ; STAT: no frame has started

        ldi   r3, 0
        ldi   r4, 0
        ld    osr, [PULSES]
        ld    r0, [TICK]
        sync  r0
        teste LU.EV0                ; the silence before the start says nothing about the other end

; The other work
work:   teste LU.EV0                ; the end of a frame, or of a link pulse
        bnz   end
        addi  r4, 0
        bnz   on
        ld    r1, [HEAD]            ; the receiver waits until the host has read this buffer
        ld    r0, [r1+END]
        addi  r0, 0
        bz    arm
on:     addi  r3, 0
        bnz   rest
        ld    r0, [TICK]
        sync  r0
        jal   r5, loop              ; one tick, in which the last word that started also ends
        ld    r0, [REQUEST]
        addi  r0, 0
        bnz   start
        djnz  osr, rest

        jal   r5, loop
        ldi   r0, RAW
        st    r0, LU.TXC
        ldi   r0, PULSE
        st    r0, LU.TXD
        waite LU.TXE                ; at once, because nothing else is being sent
        ld    osr, [PULSES]
        ld    r0, [LINK]
        addi  r0, -1
        bn    rest
        st    r0, [LINK]
rest:   jal   r5, loop
        jmp   work

start:  ld    r2, [LIST]
        ld    r0, [r2]
        st    r0, LU.TXC
        ld    r3, [REQUEST]
        jal   r5, loop
        ld    r0, [r2+1]            ; 8 bits if the number of bytes is odd. That is too short for `loop`, so the next word goes too
        st    r0, LU.TXD
        ldi   r0, MANCHESTER
        st    r0, LU.TXC
        waite LU.TXE
        ld    r0, [r2+2]
        st    r0, LU.TXD
        addi  r2, 3
        jmp   rest

arm:    jal   r5, loop
        addi  r1, WORDS
        ld    r4, [ROOM]
        st    r0, LU.CRCL           ; the seed
        ld    r0, [C_ON]
        st    r0, LU.CTRL
        jmp   rest

end:    jal   r5, loop              ; the last word may have come with it
        ldi   r0, LINK_LIFE
        st    r0, [LINK]
        ld    r0, LU.STAT
        tsti  r0, S_HUNT
        bnz   rest
        ld    r4, LU.RXS            ; the last byte, if their number is odd
        st    r4, [r1]
        ld    r4, [C_OFF]
        st    r4, LU.CTRL
        ld    r4, [HEAD]
        st    r0, [r4+LAST]
        jal   r5, loop
        ld    r0, LU.CRCL
        ld    isr, [GOOD_L]
        cmp   r0, isr
        bnz   bad
        ld    r0, LU.CRCH
        ld    isr, [GOOD_H]
        cmp   r0, isr
        bnz   bad
        jal   r5, loop
        st    r1, [r4+END]
        ld    r4, [r4]
        st    r4, [HEAD]
        jmp   told
bad:    jal   r5, loop
        ld    r0, [DAMAGED]
        addi  r0, 1
        st    r0, [DAMAGED]
told:   notify 1
        ldi   r4, 0
        jmp   rest

; The words. A word to send has to be there 24 instructions after TXE, and a received one is lost 24 after RXF.
loop:   waite LU.TXE | LU.RXF, get, to
        bz    other
        tsti  isr, F_RXF
        bz    next
        ld    r0, LU.RXD
        st    r0, [r1]
        tsti  isr, F_TXE
        bz    stored
next:   djnz  r3, more
        st    r3, [REQUEST]
        notify 2
        ld    osr, [PULSES]
        jmp   sent
more:   ld    r0, [r2]
        st    r0, LU.TXD
        addi  r2, 1
        cmpi  r3, RAW_WORDS + 1
        bnz   sent
        ldi   r0, RAW               ; from the next word on
        st    r0, LU.TXC
sent:   tsti  isr, F_RXF
        bz    loop
stored: addi  r1, 1
        djnz  r4, loop
        ldi   r4, 1                 ; too long: stay in the last word, and spoil the CRC
        addi  r1, -1
        st    r0, LU.CRCL
        jmp   loop
other:  jr    r5
