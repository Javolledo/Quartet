; I2S receive: on request, [WORDS] words from the start of a left channel go to the data memory at [WHERE].

.equ WHERE, 0
.equ WORDS, 1
.equ CTRL_OFF, 2
.equ CTRL_ON, 3             ; the same with RXEN

wait:   waite MAIL0                 ;! old MAIL0: Capture.start clears FLAGS before RUN (external_clock.py:96)
        ld    r1, [WHERE]
        ld    r2, [WORDS]
        ld    r5, [CTRL_ON]
        ld    r0, LU.RXD
        teste LU.RXF | LU.EV0
        waite LU.EV0                ; now it is a whole frame to the next one: no race between EV0 and the first word
        st    r5, LU.CTRL
lead:   waite LU.RXF                ; words before the left channel
        ld    r0, LU.RXD
        teste LU.EV0                ; it comes with the last word of the right channel
        bz    lead

next:   waite LU.RXF
        ld    r0, LU.RXD
        st    r0, [r1]
        addi  r1, 1
;SPARE
        djnz  r2, next

        ld    r5, [CTRL_OFF]
        st    r5, LU.CTRL
        notify 1
        jmp   wait
