; LIN responder. It waits for a break, checks the sync field, looks the identifier up in its slots and then publishes
; the response of that slot or stores the one that comes. It runs on the clock of the chip, which is far better than the
; 0.5 % of a commander, and so it does not measure the sync field. The computer fills the slots.
; No part of a frame has a time limit: LIN 2.2A, 2.3.2, leaves that to the tools that test a network. A break ends
; whatever is going on (2.3.1.2), and it shows wherever it falls, because the byte that it falls into has no stop bit.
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
.equ S_WORDS, 4         ; nine words of buffer
.equ S_BUF, 13          ; computer at the start, then thread: buffer of this slot, to send or received
.equ PUBLISH, 0x80
.equ SYNC_SEEN, 0xAA80  ; 0x55 and its stop bit, as received
.equ BREAK_SEEN, 21     ; half bits low that only a break can be
.equ STOP_SEEN, 19      ; half bits that have passed when a low stop bit is read
.equ WORD_BITS, 10

; r0 half a bit, r1 slot or count of low half bits, r2 bits, r3 compare, r4 bytes left, r5 return address
        ld r0, [HALF]
        hi BUS

idle:   waitp BUS, 0            ; not waiting for it to be high first: a break may have begun before we are back here
        ldi r1, 0
        sync r0
low:    waitt r0
        tstp BUS, 1
        bnz rose                ; bnz: it is high
        addi r1, 1
        jmp low
rose:   cmpi r1, BREAK_SEEN
        bn idle                 ; bn: it was lower: a byte, not a break

        call byte
        li r3, SYNC_SEEN
        cmp isr, r3
        bnz other
        call byte
        or isr, isr             ; n: bit 15 is the stop bit
        bnn other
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
        jmp other

take:   andi r4, 0x0F
        ld r2, [FREE]           ; not into the slot: the computer may be reading what it has
        own r2, r2
        st r2, [SPARE]
more:   call byte               ; for as long as it takes: the next break ends the wait
        ld r2, [SPARE]
        st isr, [r2]
        addi r2, 1
        st r2, [SPARE]
        or isr, isr
        bnn no_stop
        djnz r4, more
        jmp done

no_stop:
        cmpi isr, 0
        bnz spoilt              ; with data in it: an error, also if a break has cut this byte
        ; all low, stop bit too: the break of the next frame, or a framing error in a byte 0x00
        ldi r2, BREAK_SEEN - STOP_SEEN
zero:   waitt r0
        tstp BUS, 1
        bnz done                ; it rose too soon for a break
        djnz r2, zero
        ; a break. With bytes before it, the response is incomplete and the computer has to see that
        ld r2, [FREE]
        own r2, r2
        addi r2, 1              ; where SPARE is if this byte is the only one
        ld r3, [SPARE]
        cmp r2, r3
        bz broke
        call hand
broke:  ldi r1, BREAK_SEEN
        jmp low
done:   call hand
        jmp idle
spoilt: call hand

; A byte that does not belong here. Without its stop bit a break may have begun: the count of low half bits goes on
; from what the byte shows, two for each sample that was low, back from the stop bit.
other:  or isr, isr
        bn idle                 ; it has its stop bit
        ldi r1, STOP_SEEN       ; low from the start edge
        cmpi isr, 0
        bz low
        ldi r1, 1
back:   add isr, isr            ; n: the sample before was high
        bn low
        addi r1, 2
        jmp back

; the buffer that has received becomes that of the slot in r1, and the old one of the slot receives next
hand:   ld r2, [r1+S_BUF]
        ld r3, [FREE]
        st r3, [r1+S_BUF]
        st r2, [FREE]
        ld r3, [r1+S_DONE]
        addi r3, 1
        st r3, [r1+S_DONE]
        ret

; the publisher of a response counts it too
complete:
        ld r3, [r1+S_DONE]
        addi r3, 1
        st r3, [r1+S_DONE]
        jmp idle

; receives one byte into isr
byte:   waitp BUS, 0
        sync r0
        waitt r0                ; the middle of the start bit
        ldi isr, 0
        in BUS
        ldi r2, WORD_BITS-1
bit:    waitt r0
        waitt r0
        in BUS
        djnz r2, bit
        ret
