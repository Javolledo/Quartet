; SD host, CMD line and clock: sends one command, receives its response, leaves 8 clocks free.
; Data page (words 0 to 7 belong to the other thread, host_dat.s):
;   [16] job: 1 = command, 2 = new clock. The thread writes 0 at the end
;   [17] words of the response: 0, 3 (48 bits) or 9 (136 bits and the 8 clocks after it)
;   [18] to [20] the 48 bits of the command
;   [21] clocks of the chip to wait for the start bit, with the last 16 bits of the command   [22] clocks of the chip after the end
;   [23] 1 = a response came   [24] to [32] the response, first word with 15 bits (the start bit is not there)
;   [33] DIV   [34] MID

.equ JOB, 16
.equ WORDS, 17
.equ CMD, 18
.equ TIMEOUT, 21
.equ GAP, 22
.equ CAME, 23
.equ RESP, 24
.equ NEW_DIV, 33
.equ NEW_MID, 34
.equ CTRL_OFF, 0x108D      ; TXSYNC FABEN HUNT MSB TXEN: the receiver forgets what it had
.equ CTRL_15, 0x1E87       ; TXSYNC FABEN MSB RXEN TXEN, words of 15 bits
.equ CTRL_16, 0x1F87       ; the same with 16
.equ TXC_WORD, 0x1F        ; 16 bits, CLK runs

; After a stop in the middle of a command the line unit has sent its word, at most, and released CMD.
start:  ld    r0, [NEW_MID]
        st    r0, LU.MID   ; first MID: the clock makes no short pulse
        ld    r0, [NEW_DIV]
        st    r0, LU.DIV   ; here and not by the host, so that the phase of CLK against the other thread is always the same
        ldi   r0, TXC_WORD
        st    r0, LU.TXC   ; now CLK may run
        ldi   r0, 0
        st    r0, [JOB]
main:   waite MAIL0        ;! old MAIL0: start clears JOB, so early wake loops back to main
        ld    r0, [JOB]
        cmpi  r0, 1
        bz    command
        cmpi  r0, 2
        bz    start
        jmp   main

command:
        ldi   r0, 0
        st    r0, [CAME]
        li    r0, CTRL_OFF
        st    r0, LU.CTRL
        ld    r0, LU.RXD
        ldi   r0, TXC_WORD
        st    r0, LU.TXC
        teste LU.TXE | LU.RXF | LU.EV0
        ld    r0, [CMD]
        st    r0, LU.TXD
        waite LU.TXE       ; it starts with the next falling edge of CLK
        ld    r0, [CMD+1]
        st    r0, LU.TXD
        li    r0, CTRL_15
        st    r0, LU.CTRL  ; the eFPGA keeps it deaf until the command has ended
        waite LU.TXE
        ld    r0, [CMD+2]
        st    r0, LU.TXD
        waite LU.TXE
        ld    r2, [WORDS]
        cmpi  r2, 0
        bz    sent
        ldi   r1, RESP
        own   r1, r1
        li    r3, CTRL_16
        ld    r0, [TIMEOUT]
        sync  r0           ; the last 16 bits still have to go out
        waite LU.EV0, to
        bz    sent         ; no start bit
first:  ld    r0, LU.STAT  ; a word keeps the size that CTRL had at its first bit: wait for that bit
        swap  r0, r0
        tsti  r0, 15
        bz    first
        st    r3, LU.CTRL
word:   waite LU.RXF
        ld    r0, LU.RXD
        st    r0, [r1]
        addi  r1, 1
        djnz  r2, word
        ldi   r0, 1
        st    r0, [CAME]
sent:   ld    r0, LU.STAT
        tsti  r0, 1
        bnz   sent
        li    r0, CTRL_OFF
        st    r0, LU.CTRL
        ld    r0, [GAP]    ;@ r0 = 32..3120
        sync  r0
        waitt r0
        ldi   r0, 0
        st    r0, [JOB]
        notify 1
        jmp   main
