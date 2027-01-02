; SPI listen, second thread of the same line unit: where each transfer ends. When the select rises, the first thread takes the last
; word and waits for the next one. Then its END and its PC say how many words there are.

.equ LIST_END, 0            ; the last entry of the list
.equ TRANSFERS, 1           ; room in the list
.equ PC, 2                  ; address of the PC of the first thread
.equ LIST, 13               ; before the first entry. Each has three words: time, PC, END

        ld    r4, [TRANSFERS]
        ld    r5, [PC]
        ldi   r3, LIST
        own   r3, r3                ; its address in the page of this thread
        st    r3, [LIST_END]
        waite MAIL0                 ;! old MAIL0: Listener.start clears FLAGS for both threads before RUN (external_clock.py:96)
        teste LU.EV0

next:   waite LU.EV0                ; the select has risen
        ld    r0, LU.CAP
        st    r0, [r3+3]
        addi  r3, 3
        st    r3, [LIST_END]
        ld    r0, [r5]              ; the sixth instruction: by now the first thread waits again, 21 clocks after its last RXF
        ld    r1, PAIR.2
        st    r0, [r3+1]
        st    r1, [r3+2]
        djnz  r4, next
        notify 1
stop:   jmp   stop
