; LIN responder. It waits for a break, checks the sync field, looks the identifier up in its slots and then publishes
; the response of that slot or stores the one that comes. It runs on the clock of the chip, which is far better than the
; 0.5 % of a commander, and so it does not measure the sync field. The computer fills the slots.
.equ HALF, 0            ; clocks of half a bit
.equ HEADERS, 1         ; thread: identifiers received
.equ LAST, 2            ; thread: the last of them, as a received word
.equ CLASHES, 3         ; thread: responses stopped because the bus did not carry them
.equ SPARE, 4           ; thread: pointer in a buffer, while r2 counts bits
.equ FREE, 5            ; thread: the buffer that receives. A slot takes it, and gives its own, when a response is all in
.equ EXTRA, 16          ; computer: one buffer of nine words more than the slots have
.equ SLOTS, 96          ; computer: ten slots of sixteen words
.equ N_SLOTS, 10
.equ SLOT_SIZE, 16
; words of a slot
.equ S_PID, 0           ; the identifier as received (start, data, stop), 0 for a free slot
.equ S_CONTROL, 1       ; bytes with the checksum, PUBLISH
.equ S_DONE, 2          ; thread: responses completed
.equ S_WINDOW, 3        ; half bits of waiting for the whole response, up to the start of its last byte
.equ S_WORDS, 4         ; nine words of buffer
.equ S_BUF, 13          ; computer at the start, then thread: buffer of this slot, to send or received
.equ PUBLISH, 0x80
.equ SYNC_SEEN, 0xAA80  ; 0x55 and its stop bit, as received
.equ BREAK_SEEN, 21     ; half bits low that only a break can be
.equ STOP_SEEN, 19      ; half bits that have passed when a low stop bit is read
.equ HEADER_WINDOW, 40  ; half bits to wait for a byte of the header
.equ WORD_BITS, 10
.equ BYTE_HALVES, 19    ; from the start edge of a byte to the sample of its stop bit

; r0 half a bit, r1 slot or count of low half bits, r2 bits, r3 compare or time left, r4 bytes left, r5 return address
        ld r0, [HALF]
        hi BUS

idle:   waitp BUS, 1
        waitp BUS, 0
        ldi r1, 0
        sync r0
low:    waitt r0
        tstp BUS, 1
        bnz rose                ; bnz: it is high
        addi r1, 1
        jmp low
rose:   cmpi r1, BREAK_SEEN
        bn idle                 ; bn: it was lower: a byte, not a break

        ldi r3, HEADER_WINDOW
        call byte
        li r3, SYNC_SEEN
        cmp isr, r3
        bnz idle
        ldi r3, HEADER_WINDOW
        call byte
        st isr, [LAST]
        ld r1, [HEADERS]
        addi r1, 1
        st r1, [HEADERS]

        ldi r1, SLOTS
        own r1, r1
        ldi r2, N_SLOTS
find:   ld r3, [r1+S_PID]
        cmp r3, isr
        bz found
        addi r1, SLOT_SIZE
        djnz r2, find
        jmp idle
found:  ld r4, [r1+S_CONTROL]
        tsti r4, PUBLISH
        bz take
        andi r4, 0x0F
        waitt r0                ; response space of one bit
        waitt r0
        ld r2, [r1+S_BUF]
        own r2, r2
give:   ld osr, [r2]
        ; send and read back
        mov r3, osr
        shl r3, r3
        shl r3, r3
        shl r3, r3
        shl r3, r3
        shl r3, r3
        shl r3, r3
        st r2, [SPARE]
        ldi isr, 0
        ldi r2, WORD_BITS
sbit:   waitt r0
        out BUS
        waitt r0
        in BUS
        djnz r2, sbit
        cmp isr, r3
        bnz clash
        ld r2, [SPARE]
        addi r2, 1
        djnz r4, give
        jmp complete
clash:  hi BUS
        ld r1, [CLASHES]
        addi r1, 1
        st r1, [CLASHES]
        jmp idle

take:   andi r4, 0x0F
        ld r2, [FREE]           ; not into the slot: the computer may be reading what it has
        own r2, r2
        st r2, [SPARE]
        ld r3, [r1+S_WINDOW]    ; not set again: the limit is for the response and not for each byte
more:   sync r0
wait:   waitp BUS, 0, to
        bnz came                ; bnz: it went low
        waitt r0
        djnz r3, wait
        jmp short
came:   call bits
        ld r2, [SPARE]
        st isr, [r2]
        addi r2, 1
        st r2, [SPARE]
        tstp BUS, 1
        bnz high
        cmpi isr, 0
        bnz swap                ; a framing error: the computer sees the stop bit of that word
        ; all low, stop bit too: the break of the next frame, or a framing error in a byte 0x00
        ldi r2, BREAK_SEEN - STOP_SEEN
zero:   waitt r0
        tstp BUS, 1
        bnz swap                ; it rose too soon for a break
        djnz r2, zero
        ldi r1, BREAK_SEEN
        jmp low
high:   addi r4, -1
        bz swap
        cmpi r3, BYTE_HALVES+1
        bn short                ; bn: no time left for another byte
        addi r3, -BYTE_HALVES
        jmp more

; The time of the response is over. With no byte, nobody answered. With some, the computer has to see that.
short:  ld r2, [FREE]
        own r2, r2
        ld r3, [SPARE]
        cmp r2, r3
        bz idle
        ldi r2, 0
        st r2, [r3]             ; a word without stop bit, where it stopped
swap:   ld r2, [r1+S_BUF]
        ld r3, [FREE]
        st r3, [r1+S_BUF]
        st r2, [FREE]
complete:
        ld r3, [r1+S_DONE]
        addi r3, 1
        st r3, [r1+S_DONE]
        jmp idle

; receives one byte into isr, after at most r3 half bits of waiting; if none comes, back to idle.
byte:   sync r0
edge:   waitp BUS, 0, to
        bnz bits
        waitt r0
        djnz r3, edge
        jmp idle
; the bits of a byte whose start edge has just come
bits:   sync r0
        waitt r0                ; the middle of the start bit
        ldi isr, 0
        in BUS
        ldi r2, WORD_BITS-1
bit:    waitt r0
        waitt r0
        in BUS
        djnz r2, bit
        ret
