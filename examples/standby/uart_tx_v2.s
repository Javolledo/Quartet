; The new version, for the thread with the higher number. While thread 0 runs it sends what uart_tx.s sends, 8N2.
; From the first slot that starts without thread 0 it sends 8E1: the same 11 bits, the first stop bit is now the parity.
; The instructions from the start of the slot to the read of HEAD are those of the old one: that is what has to stay.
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
        ld r7, SYS.RUN
        tsti r7, 1
        bnz send                ; thread 0 runs: as it does
        par r7, osr             ; 1: the byte has an odd number of ones, and the bit stays 1
        bnz send
        ldi r7, 0
        ldih r7, 2              ; bit 9, the parity
        xor osr, r7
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
