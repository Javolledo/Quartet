; LIN commander: one frame each time the computer asks. Break, sync field and identifier, then it either publishes the
; response or collects it. Every byte that it sends is read back, so that a second sender or a short circuit is seen.
; The computer makes the frame words (start, data, stop) and the checksum. Times count in half bits.
.equ GO, 0              ; computer: number of the frame asked for
.equ DONE, 1            ; thread: number of the last one finished
.equ PID, 2             ; computer: frame word of the protected identifier
.equ NSEND, 3           ; computer: bytes of a response to publish, 0 to collect one
.equ NRECV, 4           ; computer: bytes of a response to collect, 0 to publish one
.equ WINDOW, 5          ; computer: half bits that the whole response may take
.equ STATUS, 6          ; thread: OK, STUCK or CLASH
.equ GOT, 7             ; thread: bytes collected
.equ HALF, 8            ; clocks of half a bit
.equ BUFFER, 64
.equ OK, 0
.equ STUCK, 1           ; the bus was low before the break
.equ CLASH, 2           ; the bus did not carry what was sent
.equ BREAK_HALVES, 28   ; 14 bits, one more than the least
.equ SYNC_WORD, 0x2AA   ; 0x55 between its start and stop bits
.equ WORD_BITS, 10
.equ BYTE_HALVES, 19     ; from the start edge of a byte to the sample of its stop bit

; r0 half a bit, r1 byte number, r2 bits, r4 number of the frame, r5 return address
        ld r0, [HALF]
        ldi r4, 0
        hi BUS

loop:   ld r1, [GO]
        cmp r1, r4
        bz loop
        mov r4, r1
        ldi r1, 0
        st r1, [GOT]
        ldi r3, STUCK
        tstp BUS, 1
        bz report               ; bz: it is not high
        sync r0
        waitt r0
        lo BUS
        ldi r2, BREAK_HALVES
break:  waitt r0
        djnz r2, break
        hi BUS
        waitt r0                ; with the wait of the next byte, a delimiter of one bit and a half
        waitt r0
        li osr, SYNC_WORD
        call send
        ld osr, [PID]
        call send
        ldi r1, 0
        ld r3, [NSEND]
        cmpi r3, 0
        bz collect

publish:
        mov r2, r1
        addi r2, BUFFER
        own r2, r2
        ld osr, [r2]
        call send
        addi r1, 1
        ld r3, [NSEND]
        cmp r1, r3
        bnz publish
        jmp good

collect:
        ld r3, [WINDOW]         ; not set again: the limit is for the response and not for each byte
next:   sync r0
edge:   waitp BUS, 0, to
        bnz start               ; bnz: it went low
        waitt r0
        addi r3, -1
        bnn edge
        jmp good                ; GOT says how far it came
start:  sync r0
        addi r3, -BYTE_HALVES   ; charged now, while there is time: at a high rate there is none after the byte
        bn good                 ; bn: this byte would end too late
        waitt r0                ; the middle of the start bit
        ldi isr, 0
        in BUS
        ldi r2, WORD_BITS-1
bit:    waitt r0
        waitt r0
        in BUS
        djnz r2, bit
        mov r2, r1
        addi r2, BUFFER
        own r2, r2
        st isr, [r2]
        addi r1, 1
        st r1, [GOT]
        tstp BUS, 1             ; a low stop bit ends the response
        bz good
        ld r2, [NRECV]
        cmp r1, r2
        bnz next

good:   ldi r3, OK
report: hi BUS
        st r3, [STATUS]
        st r4, [DONE]
        jmp loop

; sends the word in osr. It ends in the middle of the stop bit, with the deadline at its end.
send:   mov r3, osr
        shl r3, r3              ; where ten bits end up in isr
        shl r3, r3
        shl r3, r3
        shl r3, r3
        shl r3, r3
        shl r3, r3
        ldi isr, 0
        ldi r2, WORD_BITS
sbit:   waitt r0
        out BUS
        waitt r0
        in BUS
        djnz r2, sbit
        cmp isr, r3
        bz sent
        ldi r3, CLASH
        jmp report
sent:   ret
