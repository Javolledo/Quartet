; 10BASE-T, full duplex. One thread, with eth10.v in its line unit.
; A word of 16 bits lasts 24 instructions in each direction. So `loop` moves the words, and everything else runs when it has
; nothing to do, in pieces from the instruction after `jal r5, loop` to the next one. `loop` reads a received word with its 5th
; instruction and writes the next one to send with its 7th, or its 11th if both come together. With the 2 that lead to the
; piece, a piece can have 11 instructions if both directions may be busy, 15 with the receiver off and 17 with nothing to send.
;
; r1 where the next received word goes. r2 next word to send. r3 words that still have to start, 0 = nothing to send.
; r4 room for received words, 0 = receiver off. r5 where the other work goes on. osr looks at the request until the next link pulse.

; Page of the thread. Written once by the host, except HEAD, STATE and HEARD
.equ HEAD, 0                ; address of the buffer that is being filled
.equ LIST, 1                ; address of the list: TXC of the first word, and the words
.equ ROOM, 2                ; words of the longest frame, plus 1
.equ PULSES, 3              ; looks at the request between two link pulses
.equ GOOD_L, 4              ; CRC register after a good frame
.equ GOOD_H, 5
.equ C_ON, 6                ; CTRL with the receiver, and without it
.equ C_IDLE, 7
.equ C_STEP, 8              ; C_IDLE without HUNT. Each change between both gives the CRC one bit more, see eth10.v
.equ SPAN, 9                ; lengths that a frame can have
.equ REQUEST, 10            ; address of the request: words of LIST, less the first one. Cleared when they start
.equ STATE, 11              ; STAT at the end of the frame
.equ HEARD, 12              ; when the other end was heard, in units of 2^16 clocks
; State for the host
.equ DAMAGED, 13            ; frames that were dropped
.equ LINK, 14               ; 0 when the other end has been silent for LINK_LIFE
; Then one word for each buffer: 0 = free, or the address after its last byte, in bytes. And then the request, because the host
; reads all of it in one burst, and what comes last is the newest.

; A buffer: address of the next one, address of its word in the table, words
.equ NEXT, 0
.equ FULL, 1
.equ WORDS, 2

.equ RAW, 0x1F              ; TXC: 16 bits, and tag 0
.equ MANCHESTER, 0x0F
.equ RAW_WORDS, 6           ; at the end of the list: end of the frame and most of the gap
.equ PULSE, 1               ; one positive bit of a raw word
; In units of 2^16 clocks, 1.09 ms. The standard asks for 50 to 150 ms, and for 2 to 7 ms
.equ LINK_LIFE, 92          ; without a sign of the other end there is no link, and two pulses are not in a row
.equ PULSE_MIN, 4           ; less than this between two pulses is noise
.equ SHORTEST, 64           ; bytes of a frame

.equ F_TXE, 1
.equ F_RXF, 2
.equ S_HUNT, 4              ; STAT: no frame has started
.equ S_SILENT, 0x10         ; STAT: no carrier
.equ S_BYTE, 8              ; high byte of STAT: bits after the last whole word. A byte, and up to 7 that do not count

        ldi   r3, 0
        ldi   r4, 0
        st    r3, [LINK]
        nowh  r0
        addi  r0, 0 - LINK_LIFE
        st    r0, [HEARD]
        ld    osr, [PULSES]
        ld    r0, [C_IDLE]          ; the last run can have ended in the middle of a frame
        st    r0, LU.CTRL
        ld    r0, LU.RXD            ; and nobody has read its last word
        teste LU.EV0 | LU.TXE       ; the silence before the start says nothing about the other end

; The other work. With nothing to send it looks for the end of a frame every 15 instructions, because the next one can come after
; 47 bits if there is a repeater in between
rest:   jal   r5, loop
work:   teste LU.EV0                ; the end of a frame, or of a link pulse
        bnz   end
        addi  r4, 0
        bz    free
on:     addi  r3, 0
        bnz   rest
        nowh  r0
        ld    isr, [HEARD]
        sub   r0, isr
        cmpi  r0, LINK_LIFE
        bn    heard
        jal   r5, loop
        teste LU.EV0
        bnz   end
        nowh  r0
        addi  r0, 0 - LINK_LIFE     ; keeps the age there: with 16 bits it would look new again after 71 s
        st    r0, [HEARD]
        ldi   r0, 0
        st    r0, [LINK]
heard:  jal   r5, loop
        teste LU.EV0
        bnz   end
        ld    r2, [REQUEST]
        ld    r3, [r2]
        addi  r3, 0
        bnz   start
        djnz  osr, rest

        ldi   r0, RAW
        st    r0, LU.TXC
        ldi   r0, PULSE
        st    r0, LU.TXD
        waite LU.TXE                ; at once, because nothing else is being sent
        ld    osr, [PULSES]
        jmp   rest

; The last of the RAW_WORDS has started 30 instructions ago or more, so it has ended. The gap is its 96 bits, less the 3 positive ones
; of the first word, and the time until the first TXD.
; From here on the host may write the next list over this one: a word of the host never takes less than a word of the line.
start:  ld    r0, [LIST]
        ld    r0, [r0]
        st    r0, LU.TXC
        ldi   r0, 0
        st    r0, [r2]
        ld    r2, [LIST]
        notify 2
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

told:   notify 1
free:   ld    r1, [HEAD]            ; the receiver waits until the host has read this buffer
space:  ld    r0, [r1+FULL]
        ld    r0, [r0]
        addi  r0, 0
        bz    arm
        jal   r5, pump
        ldi   r4, 0
        ld    r0, [C_IDLE]          ; HUNT also tells `end` that no frame has started
        st    r0, LU.CTRL
        jmp   on

arm:    jal   r5, pump
        addi  r1, WORDS
        ld    r4, [ROOM]
        ld    r0, [C_ON]
        st    r0, LU.CTRL
        st    r0, LU.CRCL           ; the seed. Not earlier, because C_ON can change HUNT
        jmp   rest

; The second pulse in a row makes the link
pulse:  jal   r5, loop
        nowh  r0
        ld    isr, [HEARD]
        sub   r0, isr
        addi  r0, 0 - PULSE_MIN
        cmpi  r0, LINK_LIFE - PULSE_MIN
        bnn   noise
        st    r5, [LINK]            ; anything but 0
since:  nowh  r0
        st    r0, [HEARD]
        jmp   rest
noise:  ld    r0, [LINK]            ; does not keep a link alive. Without one, this pulse can be the first good one
        addi  r0, 0
        bz    since
        jmp   rest

; From here to `check` every instruction counts. The last whole word may have come just now, so r1 and r4 are in use until `loop` has
; stored it.
end:    ld    r0, LU.STAT
        tsti  r0, S_SILENT
        bz    rest                  ; the silence was a fault in a preamble, and the frame goes on
        tsti  r0, S_HUNT
        bnz   pulse
; The CRC waits 7 bits before the end, and the frame ends `r4 mod 8` bits before it. So it needs 7 - r4 mod 8 bits more, and it
; needs them before the next preamble.
        st    r0, [STATE]           ; before RXEN = 0 clears the number of bits
        ld    r0, [C_STEP]
        st    r0, LU.CTRL
        jal   r5, loop
        ld    r4, [STATE]
        swap  r4, r4                ; bits after the last whole word
        ld    r0, [C_IDLE]
        ld    isr, [C_STEP]
        tsti  r4, 4
        bnz   two
        st    r0, LU.CTRL
        st    isr, LU.CTRL
        st    r0, LU.CTRL
        st    isr, LU.CTRL
two:    tsti  r4, 2
        bnz   one
        st    r0, LU.CTRL
        st    isr, LU.CTRL
one:    jal   r5, pump
        tsti  r4, 1
        bnz   check
        st    r0, LU.CTRL
check:
        ld    r0, LU.CRCL
        ld    isr, [GOOD_L]
        cmp   r0, isr
        bnz   bad
        ld    r0, LU.CRCH
        ld    isr, [GOOD_H]
        cmp   r0, isr
        bnz   bad
        ld    r0, LU.RXS            ; the last byte, if their number is odd
        st    r0, [r1]
        jal   r5, pump
        add   r1, r1                ; from words to bytes
        nowh  r0
        st    r0, [HEARD]
        tsti  r4, S_BYTE
        bz    whole
        addi  r1, 1
whole:  mov   r0, r1
        ld    r4, [HEAD]
        sub   r0, r4
        sub   r0, r4
        addi  r0, 0 - 2 * WORDS - SHORTEST
        ld    isr, [SPAN]
        cmp   r0, isr               ; without sign, so this finds the short ones too
        bnn   bad
        jal   r5, pump
        ld    r0, [r4+FULL]
        st    r1, [r0]
        st    r5, [LINK]
        ld    r1, [r4+NEXT]
        st    r1, [HEAD]
        notify 1
        jmp   space
bad:    jal   r5, pump
        nowh  r0
        st    r0, [HEARD]
        ld    r0, [DAMAGED]
        addi  r0, 1
        st    r0, [DAMAGED]
        jmp   told

; The last word is in memory and RX is off. Only TX needs service until we arm again.
; With a word to send the call takes 10 instructions, leaving 14 for the work above.
pump:   teste LU.TXE
        bz    other
        djnz  r3, put
        ld    osr, [PULSES]
        ret
put:    ld    osr, [r2]
        st    osr, LU.TXD
        addi  r2, 1
        cmpi  r3, RAW_WORDS + 1
        bnz   other
        ldi   osr, RAW
        st    osr, LU.TXC
        jmp   pump                  ; the change of code took two more instructions

; The words. A word to send has to be there 24 instructions after TXE, and a received one is lost 24 after RXF.
loop:   teste LU.TXE | LU.RXF, get
        bz    other
        tsti  isr, F_RXF
        bz    next
        ld    r0, LU.RXD
        st    r0, [r1]
        tsti  isr, F_TXE
        bz    stored
next:   djnz  r3, more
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
