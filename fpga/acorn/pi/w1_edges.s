; Keeps the time of the edges of the 1-Wire bus, for T8a: thread 3 and line unit 1 of cluster 0, beside the I2C bus. It drives nothing. The host
; starts it before a read of Linux, and stops it and takes the memory after it (w1_edges.py).
;
; Each low of the wire is two words: the low 16 bits of TIME at its fall and at its rise. An entry of the list says where more than 16 bits are needed:
; (where the word is, the high 16 bits, how many lows were left out before it). After a reset the presence and the 80 bits of an order are kept,
; and of what follows, the answer of the thermometer, only the number. An event after which the wire has the old level was something too short for
; this program: it is counted, with its last time and place.
.pin W1, uio2

.equ NEXT,     0        ; where the next word goes
.equ LIST,     1        ; where the next entry goes
.equ SKIPPED,  2        ; lows left out since the last one that was kept. The host starts with 0x8000: so the first one has an entry
.equ COUNT,    3        ; lows since the order began
.equ SHORT,    4        ; events that changed nothing
.equ SHORT_AT, 5        ; NEXT at the last of them
.equ FULL,     6        ; 1: no room, and it stopped there
.equ RESET,    7        ; clocks: a low of this or more may begin an order
.equ KEEP,     8        ; lows kept after it
.equ LIST_END, 9
.equ END,      10       ; of the piece of memory that is being filled
.equ PIECE,    11       ; address of the next piece: its start and its end. Start 0: there is none
.equ LAST_T,   12       ; the last rise
.equ LAST_H,   13
.equ FALL_T,   14
.equ FALL_H,   15
.equ RISE_T,   16
.equ RISE_H,   17

        teste LU.EV0
high:   waite LU.EV0
        call  time
        tstp  W1, 0
        bz    short_high
        st    r1, [FALL_T]
        st    r2, [FALL_H]
low:    waite LU.EV0
        call  time
        tstp  W1, 1
        bz    short_low
        st    r1, [RISE_T]
        st    r2, [RISE_H]

; how long was the low?
        ld    r3, [FALL_T]
        ld    r4, [FALL_H]
        sub   r2, r4
        cmp   r1, r3
        bnn   no_borrow
        addi  r2, -1
no_borrow:
        sub   r1, r3
        cmpi  r2, 0
        bnz   reset             ; 65536 clocks or more
        ld    r0, [RESET]
        cmp   r1, r0
        bnn   reset
bit:    ld    r1, [COUNT]
        addi  r1, 1
        st    r1, [COUNT]
        ld    r0, [KEEP]
        cmp   r0, r1
        bnn   keep
        ld    r1, [SKIPPED]
        addi  r1, 1
        st    r1, [SKIPPED]
        jmp   done

; A long low begins an order if the one before is complete or some ms ago. In the middle of an order it is a bit that an interrupt made longer
reset:  ld    r1, [COUNT]
        ld    r0, [KEEP]
        cmp   r1, r0
        bnn   begin
        ld    r1, [FALL_H]
        ld    r0, [LAST_H]
        sub   r1, r0
        cmpi  r1, 2
        bn    bit
begin:  ldi   r1, 0
        st    r1, [COUNT]

keep:   ld    r1, [FALL_T]
        ld    r2, [FALL_H]
        ld    r3, [LAST_T]
        ld    r4, [LAST_H]
        call  put
        ld    r1, [RISE_T]
        ld    r2, [RISE_H]
        ld    r3, [FALL_T]
        ld    r4, [FALL_H]
        call  put
done:   ld    r1, [RISE_T]
        st    r1, [LAST_T]
        ld    r2, [RISE_H]
        st    r2, [LAST_H]
        jmp   high

short_high:
        ldi   r4, high
        ldih  r4, high >> 8
        jmp   short
short_low:
        ldi   r4, low
        ldih  r4, low >> 8
short:  ld    r1, [SHORT]
        addi  r1, 1
        st    r1, [SHORT]
        ld    r1, [NEXT]
        st    r1, [SHORT_AT]
        jr    r4

; r2:r1 = the time of the event, all 32 bits
time:   ld    r1, LU.CAP
        now   r0
        nowh  r2
        cmp   r0, r1
        bnn   time_ok
        addi  r2, -1
time_ok:
        ret

; stores r1, with an entry if the 16 bits do not say how long after r4:r3 it was
put:    mov   r6, r2
        sub   r6, r4
        cmp   r1, r3
        bnn   put_1
        addi  r6, -1
put_1:  ld    r0, [SKIPPED]
        or    r6, r0
        bz    put_word
        ld    r3, [LIST]
        ld    r6, [LIST_END]
        cmp   r3, r6
        bz    full
        ld    r4, [NEXT]
        st    r4, [r3]
        st    r2, [r3+1]
        st    r0, [r3+2]
        addi  r3, 3
        st    r3, [LIST]
        ldi   r0, 0
        st    r0, [SKIPPED]
put_word:
        ld    r3, [NEXT]
        st    r1, [r3]
        addi  r3, 1
        ld    r0, [END]
        cmp   r3, r0
        bnz   put_next
        ld    r4, [PIECE]
        ld    r3, [r4]
        cmpi  r3, 0
        bz    full
        ld    r0, [r4+1]
        st    r0, [END]
        addi  r4, 2
        st    r4, [PIECE]
put_next:
        st    r3, [NEXT]
        ret

full:   ldi   r0, 1
        st    r0, [FULL]
stop:   jmp   stop
