; DCF77, the side that gives the time: one pulse a second, 0.1 s for a 0 and 0.2 s for a 1, and none in the last second
; of the minute. The computer queues whole minutes, which follow each other without a gap. Before the first one goes a
; lead mark, as second 58 of the minute before: without it a receiver cannot see where the minute starts.
.pin DATA, uio0
.equ HEAD, 0            ; computer: minutes queued
.equ TAIL, 1            ; thread: minutes sent
.equ TICK, 2            ; clocks of a tick
.equ TICKS, 3           ; ticks of a second
.equ FIRST, 4           ; clocks of the first tick of a second, which also takes what is left when a second is divided
.equ SHORT, 5           ; ticks of a pulse, for a 0
.equ WIDE, 6            ; for a 1
.equ QUIET, 7           ; thread: seconds without a pulse before the next lead mark
.equ MARKS, 8           ; thread: pulses of this minute
.equ RING, 128          ; 32 minutes of four words, the first bit in bit 0
.equ SIZE, 32
.equ LAST_WORD, 3
.equ LONG, 0x10         ; in the upper byte of the last word: 60 pulses, for a leap second

; r0 tick, r1 ticks left, r2 ticks until the pulse ends, r4 pulses sent, r5 return, r7 next word of the ring
        lo DATA
        ld r0, [TICK]           ;@ r0 = 300..32767
        sync r0
quiet:  ld r3, [QUIET]          ; also after a stop in the middle of a minute: no gap may look like the end of one
        cmpi r3, 0
        bz idle
        addi r3, -1
        st r3, [QUIET]
        ldi r2, 0
        call second
        jmp quiet

idle:   ld r3, [HEAD]
        ld r7, [TAIL]
        cmp r3, r7
        bz idle
        ldi r3, 3
        st r3, [QUIET]
        sync r0
        ld r2, [SHORT]
        call second
        ldi r2, 0
        call second

minute: ld r3, [TAIL]
        andi r3, SIZE-1
        shl r3, r3
        shl r3, r3
        addi r3, -RING          ; own takes the low byte, which is now RING + 4 * index
        own r3, r3
        mov r7, r3
        ld r3, [r3+LAST_WORD]
        swap r3, r3
        ldi r4, 59
        tsti r3, LONG
        bz usual
        ldi r4, 60
usual:  st r4, [MARKS]
        ldi r4, 0
bit:    tsti r4, 15
        bnz have
        mov r3, r7
        ld osr, [r3]
        addi r7, 1
have:   ld r2, [SHORT]
        tsti osr, 1
        bz pulse
        ld r2, [WIDE]
pulse:  shr osr, osr
        call second
        addi r4, 1
        ld r3, [MARKS]
        cmp r4, r3
        bnz bit
        ldi r2, 0               ; the last second
        call second
        ld r7, [TAIL]
        addi r7, 1
        st r7, [TAIL]
        notify 1
        ld r3, [HEAD]
        cmp r3, r7
        bnz minute
        ldi r3, 1               ; two seconds have passed since the last pulse, and a third one makes it clear
        st r3, [QUIET]
        jmp quiet

; One second, with a pulse of r2 ticks at its start, or none if r2 is 0. The deadline is the start of this second when
; it is called, and the start of the next one when it returns, a tick before.
second: cmpi r2, 0
        bz start
        hi DATA, t
start:  ld r3, [FIRST]          ;@ r3 = 300..32767
        waitt r3
        ld r1, [TICKS]
        addi r1, -1
tick:   addi r2, -1
        bnz keep
        lo DATA, t
keep:   waitt r0
        djnz r1, tick
        ret
