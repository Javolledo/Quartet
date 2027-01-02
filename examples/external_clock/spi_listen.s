; SPI listen, first thread: on request, the words of the bus go to the data memory until it is full. It knows nothing of transfers:
; the second thread (spi_ends.s) looks at END and at where this one waits.

.equ WHERE, 0
.equ TURNS, 1               ; room for words, in turns of four
.equ END, 2                 ; where the words of whole turns end
.equ CTRL_OFF, 3
.equ CTRL_ON, 4             ; the same with RXEN

wait:   waite MAIL0                 ;! old MAIL0: Listener.start clears FLAGS before RUN (external_clock.py:96)
        ld    r1, [WHERE]
        st    r1, [END]
        ld    r2, [TURNS]
        ld    r5, [CTRL_ON]
        ld    r6, [CTRL_OFF]
quiet:  st    r6, LU.CTRL
        waitp LU.LINE3, 0           ; no transfer
        ld    r0, LU.RXD
        teste LU.RXF
        st    r5, LU.CTRL
        tstp  LU.LINE3, 0           ; still none: so no bit was missed
        bz    quiet
        signal PAIR0

turn:
word0:  waite LU.RXF
        ld    r0, LU.RXD
        st    r0, [r1]
word1:  waite LU.RXF
        ld    r0, LU.RXD
        st    r0, [r1+1]
;SPARE
word2:  waite LU.RXF
        ld    r0, LU.RXD
        st    r0, [r1+2]
word3:  waite LU.RXF
        ld    r0, LU.RXD
        st    r0, [r1+3]
        addi  r1, 4
        st    r1, [END]
        djnz  r2, turn

full:   st    r6, LU.CTRL
        notify 1
        jmp   wait
