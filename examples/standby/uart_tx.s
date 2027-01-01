; A UART transmitter (8N2) that two threads run at the same time, with the same words. Both book every edge in the
; same clock; the chip does the one of the thread with the lower number and drops the other (spec, section 11). When a
; thread is halted, the edges of the other one are already booked.
; No instruction moves the pin at once: every edge is timed, and the level before the first one is set by the load.
; A slot is 11 bits and carries one frame, or 11 ones when the ring is empty. Both threads compute the same slot
; starts from the shared word NEXT, so their deadlines are equal for ever.
.pin   TX, uo4
.equ   BIT, 520             ; a multiple of 4: then thread 0 always runs one clock before thread 1
.equ   SHARED, 0x200        ; absolute addresses, the same for every thread
.equ   HEAD, 0              ; host: frames put in the ring
.equ   TAIL, 1              ; threads: frames taken from it
.equ   NEXT, 2              ; threads: start of the next slot. The host gives the first, a multiple of 4
.equ   RING, 16             ; 32 words, each 0x600 | byte << 1

; r0 bit time, r2 SHARED, r3 start of the slot, r4 frames taken, r5 slot time
        li r0, BIT
        li r2, SHARED
        li r5, 11 * BIT
        ld r3, [r2+NEXT]        ; join: a slot that starts now or next
        at r3
        waitt r0
        waitt r0
        waitt r0                ; two bits into it: a thread that runs has stored TAIL
        ld r4, [r2+TAIL]
        add r3, r5
        at r3

slot:   waitt r0                ; the slot starts here
        ld r1, [r2+HEAD]        ; threads 0 and 1 read it in consecutive clocks: the host cannot write between
        add r3, r5
        cmp r1, r4
        bz idle
        mov r1, r4
        andi r1, 31
        add r1, r2
        ld osr, [r1+RING]
        addi r4, 1
        jmp send
idle:   ldi osr, 0xFF
        ldih osr, 0xFF
send:   st r3, [r2+NEXT]        ; both threads store the same two values
        st r4, [r2+TAIL]
        out TX, t               ; start bit
        ldi r1, 10
bit:    waitt r0
        out TX, t
        djnz r1, bit
        jmp slot
