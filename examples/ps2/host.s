; PS/2 host. Receives the frames of the keyboard into a ring and sends one command when the computer asks. Both wires
; are open drain (the pin matrix does it), so driving a 1 releases. The computer builds and checks the frames.
.equ SEND, 0            ; computer: number of the command asked for
.equ SENT, 1            ; thread: number of the last one finished
.equ COMMAND, 2         ; computer: data, parity and stop bit, sent from bit 0
.equ RESULT, 3          ; thread: ACKED, NOT_ACKED or NO_CLOCK
.equ RX_HEAD, 4         ; thread: frames received
.equ RX_TAIL, 5         ; computer: frames taken
.equ PHASE, 6           ; longest CLK low or high inside a frame
.equ FILTER, 7          ; CLK has to keep its new level this long
.equ INHIBIT, 8         ; CLK low before a command, and to stop a broken frame
.equ SETUP, 9           ; DATA low before CLK is released
.equ ANSWER, 10         ; longest wait for the first clock of a command, in PHASEs
.equ SENT_RX, 11        ; thread: RX_HEAD at the moment the command finished
.equ RING, 64
.equ SIZE, 64
.equ ACKED, 1
.equ NOT_ACKED, 2
.equ NO_CLOCK, 3
.equ BROKEN, 1          ; a frame in the ring that stopped half way: bit 0, which a whole frame has clear
.equ FRAME_BITS, 11

; r0 PHASE, r3 RX_HEAD, r4 commands finished, r5 return address; fall and rise use r1
        ld r0, [PHASE]
        ld r3, [RX_HEAD]        ; 0 after a load: a thread that is started again goes on where it was
        ld r4, [SENT]
        hi CLK
        hi DATA

idle:   ld r1, [RX_TAIL]
        mov r2, r3
        sub r2, r1
        cmpi r2, SIZE
        bnz room
        lo CLK                  ; full: inhibit, and the keyboard keeps its codes
        jmp ask                 ; a command still goes out
room:   hi CLK
        tstp CLK, 0
        bnz receive             ; bnz: it was low
ask:    ld r1, [SEND]
        cmp r1, r4
        bnz send
        jmp idle

receive:
        ld r1, [FILTER]
        sync r1
        waitt r1
        tstp CLK, 0
        bz idle                 ; a glitch
        ldi isr, 0
        ldi r2, FRAME_BITS
rbit:   call fall
        in DATA
        call rise
        djnz r2, rbit
        mov r1, isr
store:  mov r2, r3
        andi r2, SIZE-1
        addi r2, RING
        own r2, r2
        st r1, [r2]
        addi r3, 1
        st r3, [RX_HEAD]
        jmp idle

send:   mov r4, r1
        lo CLK
        ld r1, [INHIBIT]
        sync r1
        waitt r1
        lo DATA                 ; the start bit, and the request
        ld r1, [SETUP]
        sync r1
        waitt r1
        ld osr, [COMMAND]
        hi CLK
        call rise               ; a slow pull-up: CLK is still low, and that is not the keyboard's clock
        ld r2, [ANSWER]
first:  sync r0
        waitp CLK, 0, to
        bz silent
        ld r1, [FILTER]
        sync r1
        waitt r1
        tstp CLK, 0
        bnz clocked             ; still low: the keyboard's clock and not a glitch
silent: djnz r2, first
        jmp lost
clocked:
        ldi r2, FRAME_BITS-1    ; data, parity and stop: each one after a falling edge
sbit:   out DATA
        call rise
        call fall
        djnz r2, sbit
        ldi r2, ACKED           ; at the eleventh falling edge the keyboard holds DATA low
        tstp DATA, 0
        bnz acked
        ldi r2, NOT_ACKED
acked:  call rise
        sync r0
        waitp DATA, 1, to
        jmp report
lost:   ldi r2, NO_CLOCK
report: hi DATA
        hi CLK
        st r2, [RESULT]
        st r3, [SENT_RX]
        st r4, [SENT]
        jmp idle

; CLK goes low, or high, and stays. The frame is broken if that takes longer than PHASE, or if CLK does not stay low.
fall:   sync r0
        waitp CLK, 0, to
        bz broken
        ld r1, [FILTER]
        sync r1
        waitt r1
        tstp CLK, 0
        bz broken               ; a pulse inside a frame: the keyboard may have taken it for us, so start over
        ret
rise:   sync r0
        waitp CLK, 1, to
        bz broken
        ld r1, [FILTER]
        sync r1
        waitt r1
        tstp CLK, 1
        bz rise
        ret

broken: hi DATA
        lo CLK                  ; stops the keyboard, which sends the frame again
        ld r1, [INHIBIT]
        sync r1
        waitt r1
        hi CLK
        ld r1, [SENT]
        cmp r1, r4
        bnz lost                ; it was a command of ours
held:   tstp CLK, 1
        bnz freed               ; bnz: it is high
        ld r1, [SEND]           ; somebody else holds it, maybe for ever: a command still gets its answer
        cmp r1, r4
        bnz send
        jmp held
freed:  ldi r1, BROKEN
        jmp store
