; Gives the pulse. Its partner runs tap.s and says which byte is the one. This thread catches the time of the bit, and asks for a
; pin action at an exact clock. LU.CAP has the clock of the last bit sampled, so nothing that this thread or others do can move it.
;
; The partner knows the address of the first byte too late to tell it before its bits. So this thread writes down the time of all of
; them, in every command. From the third byte on, and for the second at the last bit of the first, it knows it before.
;
; A command can end at any bit, and then a row of waits goes on with the bits of the next command. That is no harm: every row is
; shorter than the way from the select to A9, where the partner calls again. But what such a row finds does not count. Two things
; tell: COUNT moved, or the partner did not write FIRST, which this thread puts at 0 at the start.
; Up to 14 clocks per bit, so three instructions: no loop counts here, only rows of waits.

.pin TRIGGER, uo4

; Words of the page of the partner (PAIR takes numbers, not names):
;    2 LOG      its entry of the log            3 COUNT  commands that ended
;    6 FIRST    word of the first byte of the read, 9 SECOND of the second one. Bit 15: it is the one of the trigger
;    7 DELAY    from the clock in LU.CAP       8 WIDTH
;   10 FROM_D1  where to jump to wait for the bit, from D1 of the byte before
;   11 OPCODE   opcode / 2 in the low byte    12 SLOT  address of the time of the bit in the first byte
.equ OPCODE_FAST, 4
.equ START, 1               ; MAIL0: the address is at A9
.equ LOG_A7, 9              ; times of four bits, for the host: if the clock was too fast for a true log, and which bit was the last one
.equ LOG_A1, 10
.equ LOG_A0, 5              ; these two words are of the partner when there is data. It writes them later
.equ LOG_D7, 6
.equ TIMES, 56              ; to 63: the times of the bits of the first byte. The host keeps its tables out of here

        jmp   init
; The host gives the address of the first instruction to run.
later:  waite LU.EV0
        waite LU.EV0
        waite LU.EV0
        waite LU.EV0
        waite LU.EV0
        waite LU.EV0
        waite LU.EV0
        waite LU.EV0
        waite LU.EV0
        ld    r1, LU.CAP
        ld    r3, PAIR.3            ; COUNT
        cmp   r3, r5
        bnz   idle                  ; the read ended before that byte, and these bits are of the next command
fire:   ld    r3, PAIR.7            ; DELAY
        add   r1, r3
        at    r1
        hi    TRIGGER, t
        ld    r3, PAIR.8            ; WIDTH
        waitt r3
        lo    TRIGGER, t
        waitt r3
        notify 1
init:   teste MAIL0 | MAIL1         ; a command that started during the pulse is too old to follow

idle:   waite MAIL0 | MAIL1, get
        tsti  r7, START
        bnz   start
        jr    r6

start:  ld    r5, PAIR.3            ; COUNT
        waite LU.EV0                ;! old LU.EV0: tap.s clears LU.EV0 right after signal PAIR0 (tap.s:178)
        waite LU.EV0                ; A7: here this thread is never late
        ld    r1, LU.CAP
        ldi   r4, 0
        waite LU.EV0
        st    r4, PAIR.6            ; FIRST
        waite LU.EV0
        st    r4, PAIR.9            ; SECOND
        waite LU.EV0
        ld    r6, PAIR.10           ; FROM_D1
        waite LU.EV0
        ld    r2, PAIR.2            ; LOG
        waite LU.EV0
        st    r1, [r2+LOG_A7]
        waite LU.EV0                ; A1
        ld    r3, LU.CAP
        st    r3, [r2+LOG_A1]
        waite LU.EV0
        ld    r3, LU.CAP
        st    r3, [r2+LOG_A0]
        waite LU.EV0                ; D7
        ld    r1, LU.CAP
        st    r1, [TIMES]
        st    r1, [r2+LOG_D7]
        waite LU.EV0
        ld    r1, LU.CAP
        st    r1, [TIMES+1]
        waite LU.EV0
        ld    r1, LU.CAP
        st    r1, [TIMES+2]
        waite LU.EV0
        ld    r1, LU.CAP
        st    r1, [TIMES+3]
        waite LU.EV0
        ld    r1, LU.CAP
        st    r1, [TIMES+4]
        waite LU.EV0
        ld    r1, LU.CAP
        st    r1, [TIMES+5]
        waite LU.EV0                ; D1
        ld    r1, LU.CAP
        ld    r4, PAIR.9            ; SECOND: the partner has just written it
        or    r4, r4
        bn    second
        waite LU.EV0                ; D0
        ld    r3, LU.CAP
        ld    r4, PAIR.3            ; COUNT: at once, before the end of a read of one byte moves it
        st    r1, [TIMES+6]
        st    r3, [TIMES+7]
        cmp   r4, r5
        bnz   idle
        ld    r3, PAIR.12           ; SLOT
        ld    r1, [r3]
        ld    r3, PAIR.11           ; OPCODE
        tsti  r3, OPCODE_FAST
        bnz   idle                  ; the first byte of a fast read is not data
        ld    r3, PAIR.6            ; FIRST
        or    r3, r3
        bn    fire
        jmp   idle
second: jr    r6
