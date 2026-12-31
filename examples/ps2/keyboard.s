; PS/2 keyboard. Gives the clock for its own codes, which the computer queues, and for the commands of the host, which
; it answers on its own with ACK, or RESEND after a bad frame. ECHO and RESEND have their own answers.
; Both wires are open drain (the pin matrix does it), so driving a 1 releases.
.equ TX_HEAD, 0         ; computer: frames queued
.equ TX_TAIL, 1         ; thread: frames sent
.equ RX_HEAD, 2         ; thread: commands received
.equ RX_TAIL, 3         ; computer: commands taken
.equ REPLY, 4           ; thread: frame to send before the queue, 0 for none
.equ LAST, 5            ; thread: the last frame sent
.equ ACK_FRAME, 6       ; the answers, as frames: start, data, parity, stop, from bit 0
.equ RESEND_FRAME, 7
.equ ECHO_FRAME, 8
.equ ECHO_WORD, 9       ; the commands of the host, as received
.equ RESEND_WORD, 10
.equ SETUP, 11          ; DATA moves, or the host's time ends, then CLK falls
.equ LOW, 12            ; CLK low
.equ LOOK, 13           ; after CLK is released, look whether the host holds it
.equ HIGH, 14           ; rest of the high time of our frames
.equ GAP, 15            ; quiet bus before a frame
.equ ANSWER, 16         ; request of the host to the first clock
.equ SAMPLE, 17         ; CLK released to reading DATA of the host
.equ REST, 18           ; CLK high after reading, before the SETUP of the next clock
.equ CHECKED, 19        ; data and parity of a command as received
.equ TX_RING, 64
.equ RX_RING, 128
.equ SIZE, 64

; r3 RX_HEAD, r4 TX_TAIL
        ldi r3, 0
        ldi r4, 0
        hi CLK
        hi DATA

idle:   tstp CLK, 0
        bnz idle                ; bnz: it is low, the host holds the bus
        tstp DATA, 0
        bnz request
        ld r1, [REPLY]
        cmpi r1, 0
        bnz quiet
        ld r1, [TX_HEAD]
        cmp r1, r4
        bz idle
quiet:  ld r1, [GAP]
        sync r1
watch:  tstp CLK, 0
        bnz idle
        tstp DATA, 0
        bnz idle
        bndue watch
        ld osr, [REPLY]
        cmpi osr, 0
        bnz frame
        mov r1, r4
        andi r1, SIZE-1
        addi r1, TX_RING
        own r1, r1
        ld osr, [r1]
frame:  mov r0, osr
        ldi r2, 11
tbit:   out DATA
        ld r1, [SETUP]
        sync r1
        waitt r1
        tstp CLK, 0
        bnz stopped             ; the host pulled CLK: the frame goes again later
        lo CLK
        ld r1, [LOW]
        sync r1
        waitt r1
        hi CLK
        ld r1, [LOOK]
        sync r1
        waitt r1
        tstp CLK, 0
        bz high
        cmpi r2, 2
        bn sent                 ; after the last clock the host has the frame
        jmp stopped
high:   ld r1, [HIGH]
        sync r1
        waitt r1
        djnz r2, tbit
sent:   hi DATA
        st r0, [LAST]
        ld r1, [REPLY]
        cmpi r1, 0
        bz queued
        ldi r1, 0
        st r1, [REPLY]
        jmp idle
queued: addi r4, 1
        st r4, [TX_TAIL]
        jmp idle
stopped:
        hi DATA
        jmp idle

request:
        ld r1, [ANSWER]
        sync r1
        waitt r1
        tstp CLK, 0
        bnz idle
        tstp DATA, 1
        bnz idle
        ldi isr, 0
        ldi r2, 10              ; data, parity, stop
rbit:   call clock
        bnz idle
        in DATA
        call rest
        djnz r2, rbit
        ldi r2, 100             ; no stop bit: more clocks until the host releases DATA
stop:   tstp DATA, 1
        bnz ack
        call clock
        bnz idle
        call rest
        djnz r2, stop
        jmp idle
ack:    lo DATA
        call clock              ; all of the command is here: a host that holds CLK now gets its answer later
        hi DATA
        mov r1, r3
        andi r1, SIZE-1
        addi r1, -RX_RING       ; own takes the low byte, which is now RX_RING + index
        own r1, r1
        st isr, [r1]
        addi r3, 1
        st r3, [RX_HEAD]
        ld r1, [CHECKED]
        and r1, isr
        par r1, r1
        ld r0, [RESEND_FRAME]
        cmpi r1, 1              ; odd parity
        bnz answer
        li r1, 0x8000
        cmp isr, r1             ; the stop bit is the top one
        bn answer
        ld r0, [ECHO_FRAME]
        ld r1, [ECHO_WORD]
        cmp isr, r1
        bz answer
        ld r0, [LAST]
        ld r1, [RESEND_WORD]
        cmp isr, r1
        bz answer
        ld r0, [ACK_FRAME]
answer: st r0, [REPLY]
        jmp idle

; one clock for a bit of the host, up to the moment to read it. bnz afterwards: the host holds CLK.
clock:  ld r1, [SETUP]
        sync r1
        waitt r1
        lo CLK
        ld r1, [LOW]
        sync r1
        waitt r1
        hi CLK
        ld r1, [SAMPLE]
        sync r1
        waitt r1
        tstp CLK, 0
        ret
rest:   ld r1, [REST]
        sync r1
        waitt r1
        ret
