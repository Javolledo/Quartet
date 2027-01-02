; Thread 1. FIFO from thread 0, host ring in our own page, shared counts
; on page 2. State numbers and addresses are also in spacewire.py.
.equ STATE, 1
.equ RX_WR, 2
.equ RX_RD, 3
.equ GRANTED, 4
.equ ALLOWED, 5
.equ CLOCK, 9
.equ SENT, 11
.equ FAULT, 12
.equ ERRORS, 13
.equ RESET_TIME, 384
.equ WAIT_TIME, 768
.equ EEP, 7
.equ RX_ON, 0x0f82
        ldi   r0, 0               ; capture FIFO index
        ldi   r1, 0               ; received N-Chars, including terminators
        ldi   r2, 0
        li    r4, 512
        jmp   reset

; Errors are reported only in Run. Do not expose a partial packet as good.
full:   ldi   r7, 5
        jmp   fault
lost:   ldi   r7, 6
        jmp   fault
escape: ldi   r7, 3
        jmp   fault
credit: ldi   r7, 4
        jmp   fault
wire:   ld    r7, LU.STAT
        tsti  r7, 32
        bz    silent
        ldi   r7, 1
        jmp   fault
silent: ldi   r7, 2
fault:  signal FARPAIR0 | FAR0    ; stop the line before reporting the cause
        ld    r5, SYS.ERR2
        tsti  r5, 1
        bz    record
        ldi   r7, 6               ; a missing word can also look like a protocol error
record: st    r7, [r4+FAULT]
        ld    r7, [r4+ERRORS]
        addi  r7, 1
        st    r7, [r4+ERRORS]
reset:  st    r2, LU.CTRL
        st    r2, [r4+STATE]
        signal FARPAIR0 | FAR0
        li    r7, RESET_TIME
        sync  r7
        mov   r5, r1
        addi  r5, -1
        own   r5, r5
        ld    r3, [r5]
        tsti  r3, 2
        bnz   drain
        own   r5, r1
        ldi   r3, EEP
        st    r3, [r5]
        addi  r1, 1
        st    r1, [r4+RX_WR]
drain:  ld    r3, [r0+16]
        cmpi  r3, 0
        bz    cleared
        st    r2, [r0+16]
        addi  r0, 1
        andi  r0, 127
        jmp   drain
cleared:
        teste MAIL0
        st    r2, [r4+ALLOWED]
        st    r2, [r4+SENT]
        st    r1, [r4+GRANTED]
        ldi   r6, 0
        teste LU.EV0 | LU.EV1
        ldi   r3, 1
        st    r3, PAIR.1
        li    r7, RX_ON
        ld    r3, SYS.ERR2
        tsti  r3, 1
        bnz   blocked
        ; Starting without room for even one grant keeps the peer in
        ; Connecting until timeout and hides the original fault.
        mov   r3, r1
        ld    r5, [r4+RX_RD]
        sub   r3, r5
        cmpi  r3, 248
        bnn   packed
        li    r5, WAIT_TIME
        bndue empty               ; many characters were waiting: ErrorReset was longer, and
        ldi   r3, 8               ; ErrorWait counts from now, so that it is never too short
        sync  r3
empty:  ldi   r3, 1
        waitt r5
        st    r7, LU.CTRL
        st    r3, [r4+STATE]

        jmp   early
packed: mov   r3, r1
        ld    r5, [r4+RX_RD]
        sub   r3, r5
        cmpi  r3, 248
        bnn   packed
        jmp   reset

; An RXD overrun is sticky. Only the host can clear ERR2. Keep the
; link down until it does so, then retry with a fresh reset interval.
blocked:
        ld    r3, SYS.ERR2
        tsti  r3, 1
        bnz   blocked
        jmp   reset

; Before Started, only the NULL latch may change.
early:  teste LU.EV0 | LU.EV1
        bnz   reset
        bdue  ready
        ld    r3, [r0+16]
        cmpi  r3, 0
        bnz   reset
        jmp   early
ready:  ldi   r3, 2
        st    r3, [r4+STATE]
        ldi   r3, 3
        st    r3, [r4+STATE]
        signal FARPAIR1
        sync  r5
started:
        bdue  reset
        teste LU.EV0 | LU.EV1
        bnz   reset
        ld    r3, PAIR.1
        cmpi  r3, 0
        bz    connect
        ld    r3, [r0+16]
        cmpi  r3, 0
        bnz   reset
        jmp   started
connect:
        ldi   r3, 4
        st    r3, [r4+STATE]
        signal FAR1
        sync  r5
        ldi   r6, 0
wait:   bdue  reset
        teste LU.EV0 | LU.EV1
        bnz   reset
        ld    r3, [r0+16]
        cmpi  r3, 0
        bz    wait
        st    r2, [r0+16]
        addi  r0, 1
        andi  r0, 127
        addi  r3, 46
        shr   r3, r3
        cmpi  r3, 1
        bnz   reset
        ldi   r3, 5
        st    r3, [r4+STATE]
        mov   r7, r1
        jmp   fct

; r7 caches the receive limit. r6 counts credit given by the peer.
idle:   teste MAIL0
        bnz   full
        ld    r5, SYS.ERR2
        tsti  r5, 1
        bnz   lost
        teste LU.EV0 | LU.EV1
        bnz   wire
next:   ld    r3, [r0+16]
        cmpi  r3, 2
        bn    low
        st    r2, [r0+16]
        addi  r0, 1
        andi  r0, 127
        addi  r3, 46
        tsti  r3, 2
        bnz   control
normal: cmp   r1, r7
        bz    check
publish:
        ld    r5, SYS.ERR2
        tsti  r5, 1
        bnz   lost
        own   r5, r1
        st    r3, [r5]
        addi  r1, 1
        st    r1, [r4+RX_WR]
        ld    r5, LU.STAT         ; an error on the line while there are characters to read:
        tsti  r5, 48              ; stop sending now. Those that came before it are good,
        bz    next                ; and `idle` ends the connection after the last one
        signal FARPAIR0 | FAR0
        jmp   next
check:  ld    r7, [r4+GRANTED]
        cmp   r1, r7
        bz    credit
        jmp   publish
control:
        cmpi  r3, 4
        bn    fct
        cmpi  r3, 12
        bn    normal
        mov   r5, r3
        andi  r5, 62
        cmpi  r5, 30
        bnz   escape
        st    r3, [r4+CLOCK]
        jmp   next
fct:    ld    r5, [r4+SENT]
        mov   r3, r6
        sub   r3, r5
        cmpi  r3, 49
        bnn   credit
        addi  r6, 8
        st    r6, [r4+ALLOWED]
        jmp   next

; Zero is an empty slot. One is the other NULL (parity one, 47 - 46).
; This keeps a time code followed by a NULL within 28 instructions.
low:    cmpi  r3, 0
        bz    idle
        st    r2, [r0+16]
        addi  r0, 1
        andi  r0, 127
        jmp   next
