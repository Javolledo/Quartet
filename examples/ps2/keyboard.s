; PS/2 keyboard. Gives the clock for its own codes, which the computer queues, and for the commands of the host, which
; it answers on its own. What each command gets is in a table that ps2.py writes, one word for each from 0xED to 0xFF:
; the list of frames of the answer in the upper byte, and the flags below. A list ends with a 0.
; Both wires are open drain (the pin matrix does it), so driving a 1 releases.
.equ TX_HEAD, 0         ; computer: frames queued
.equ TX_TAIL, 1         ; thread: frames sent
.equ RX_HEAD, 2         ; thread: commands received
.equ RX_TAIL, 3         ; computer: commands taken
.equ REPLY, 4           ; thread: next frame of the list that is being sent, 0 for none
.equ EXPECT, 5          ; thread: the command waits for a value (ONE) or for any number of them (MANY)
.equ SETUP, 11          ; DATA moves, or the host's time ends, then CLK falls
.equ LOW, 12            ; CLK low
.equ LOOK, 13           ; after CLK is released, look whether the host holds it
.equ HIGH, 14           ; rest of the high time of our frames
.equ GAP, 15            ; quiet bus before a frame
.equ ANSWER, 16         ; request of the host to the first clock
.equ SAMPLE, 17         ; CLK released to reading DATA of the host
.equ REST, 18           ; CLK high after reading, before the SETUP of the next clock
.equ CHECKED, 19        ; data and parity of a command as received
.equ ACK_LIST, 20       ; the lists, as frames: start, data, parity, stop, from bit 0
.equ RESEND_LIST, 22
.equ LAST_LIST, 30      ; thread: the last frame sent that was not a RESEND
.equ TABLE, 32
.equ FIRST, 0xED        ; the first byte that is a command
.equ ONE, 1             ; flags: what EXPECT becomes
.equ MANY, 2            ; (0 if neither)
.equ KEEP, 4            ; EXPECT stays as it is
.equ DROP, 8            ; the frames that wait in the queue are thrown away
.equ TX_RING, 64
.equ RX_RING, 128
.equ SIZE, 64

; r3 RX_HEAD, r4 TX_TAIL
        ld r3, [RX_HEAD]        ; 0 after a load: a thread that is started again goes on where it was
        ld r4, [TX_TAIL]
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
        ld r1, [REPLY]
        cmpi r1, 0
        bnz frame
        mov r1, r4
        andi r1, SIZE-1
        addi r1, TX_RING
frame:  own r1, r1
        ld osr, [r1]
        mov r0, osr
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
        ld r1, [RESEND_LIST]
        cmp r0, r1
        bz kept
        st r0, [LAST_LIST]
kept:   ld r1, [REPLY]
        cmpi r1, 0
        bz queued
        addi r1, 1
        own r2, r1
        ld r2, [r2]
        cmpi r2, 0
        bnz more
        ldi r1, 0               ; the list has ended
more:   st r1, [REPLY]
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
ack:    tstp CLK, 0
        bnz idle
        lo DATA
        ld r1, [SETUP]
        sync r1
        waitt r1
        tstp CLK, 0
        bnz stopped             ; the host withdrew the byte before the eleventh clock
        call pulse              ; all of the command is here: a host that holds CLK now gets its answer later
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
        cmpi r1, 1              ; odd parity
        bnz bad
        li r1, 0x8000
        cmp isr, r1             ; the stop bit is the top one
        bn bad
        ror4 r1, isr            ; the byte is in bits 6 to 13
        shr r1, r1
        shr r1, r1
        andi r1, 0xFF
        ldi r0, FIRST
        sub r1, r0
        bn value                ; below the commands
        addi r1, TABLE
        own r1, r1
        ld r1, [r1]
        tsti r1, KEEP
        bnz list                ; bnz: the flag is set
        mov r0, r1
        andi r0, 3
        st r0, [EXPECT]
        tsti r1, DROP
        bz list
        ld r4, [TX_HEAD]
        st r4, [TX_TAIL]
list:   swap r1, r1
        andi r1, 0xFF
        jmp answer
value:  ld r0, [EXPECT]
        cmpi r0, 0
        bz bad                  ; nothing waits for it
        cmpi r0, ONE
        bnz yes
        ldi r0, 0
        st r0, [EXPECT]
yes:    ldi r1, ACK_LIST
        jmp answer
bad:    ldi r1, RESEND_LIST
answer: st r1, [REPLY]
        jmp idle

; one clock for a bit of the host, up to the moment to read it. bnz afterwards: the host holds CLK.
clock:  ld r1, [SETUP]
        sync r1
        waitt r1
        tstp CLK, 0
        bnz aborted
pulse:  lo CLK
        ld r1, [LOW]
        sync r1
        waitt r1
        hi CLK
        ld r1, [SAMPLE]
        sync r1
        waitt r1
        tstp CLK, 0
aborted:
        ret
rest:   ld r1, [REST]
        sync r1
        waitt r1
        ret
