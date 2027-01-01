; The battery side of SDQ, as the bq2022A and the bq26100 of TI answer: a presence pulse after a reset, four bytes of
; command (Skip ROM, Read Memory, address low and high), and then one bit for each read slot: the CRC of the last three,
; the memory from that address to its end, and the CRC of what was read. After that, or another command, it says nothing
; until the next reset. Open drain, least significant bit first.
.pin   BUS, uio0
.equ SAMPLE, 0          ; clocks from the fall to the sample of a bit that the host writes
.equ HOLD, 1            ; clocks that a 0 of the battery keeps the bus low
.equ LONG, 2            ; after that much more low time it was a reset
.equ PDH, 3             ; from the end of the reset to the presence pulse
.equ PDL, 4             ; length of the presence pulse
.equ COMMANDS, 5        ; thread: commands answered
.equ COMMAND, 8         ; thread: the four bytes of the last one
.equ MEMORY, 64         ; host: 128 bytes, one in each word

; r1 bits left, r2 command bytes left or return of give, r3 address, r4 byte being sent, r6 CRC
        hi BUS
idle:   call long               ; anything that is not a reset means nothing before the first one
        waitp BUS, 0
        jmp idle

reset:  waitp BUS, 1
        ld r0, [PDH]
        sync r0
        waitt r0
        lo BUS
        ld r0, [PDL]
        sync r0
        waitt r0
        hi BUS
        waitp BUS, 1
        ldi r2, 4
        ldi r3, COMMAND
        own r3, r3
byte:   ldi r1, 8
rbit:   call long               ; what a bit asks for is done before its end: the next one can come 1 us later
        waitp BUS, 0
        ld r0, [SAMPLE]
        sync r0
        waitt r0
        in BUS
        ldi r0, 0
        or r7, r7
        bnn zero
        ldi r0, 1
zero:   call crc
        djnz r1, rbit
        swap r7, r7
        andi r7, 0xFF
        st r7, [r3]
        addi r3, 1
        cmpi r2, 4
        bnz next
        ldi r6, 0               ; the ROM command is not in the CRC
next:   djnz r2, byte
        ld r0, [COMMAND]
        cmpi r0, 0xCC           ; Skip ROM
        bnz idle
        ld r0, [COMMAND+1]
        cmpi r0, 0xF0           ; Read Memory
        bnz idle
        ld r0, [COMMANDS]
        addi r0, 1
        st r0, [COMMANDS]
        mov r4, r6
        jal r2, give
        ldi r6, 0
        ld r3, [COMMAND+2]      ; the low byte of the address
        andi r3, 127
answer: mov r0, r3
        addi r0, MEMORY
        own r0, r0
        ld r4, [r0]
        jal r2, give
        addi r3, 1
        cmpi r3, 128
        bnz answer
        mov r4, r6
        jal r2, give
        jmp idle

; sends r4
give:   ldi r1, 8
tbit:   call long
        waitp BUS, 0
        tsti r4, 1
        bnz one
        lo BUS
one:    ld r0, [HOLD]
        sync r0
        waitt r0
        hi BUS
        mov r0, r4
        call crc
        shr r4, r4
        djnz r1, tbit
        jr r2

; the lowest bit of r0 into the CRC: x^8 + x^5 + x^4 + 1, least significant bit first
crc:    xor r0, r6
        shr r6, r6
        tsti r0, 1
        bz even
        ldi r0, 0x8C
        xor r6, r0
even:   ret

; returns when the bus is high again. If it stays low, it was a reset
long:   ld r0, [LONG]
        sync r0
        waitp BUS, 1, to
        bz reset
        ret
