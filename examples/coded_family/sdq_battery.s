; The battery side of SDQ, as a gas gauge or authentication chip of TI answers: a presence pulse after a reset, four
; bytes of command (ROM command, memory command, address low and high), and then the memory from that address, one bit
; for each read slot, until the next reset. Open drain, least significant bit first.
.pin   BUS, uio0
.equ SAMPLE, 0          ; clocks from the fall to the sample of a bit that the host writes
.equ HOLD, 1            ; clocks that a 0 of the battery keeps the bus low
.equ LONG, 2            ; after that much more low time it was a reset
.equ PDH, 3             ; from the end of the reset to the presence pulse
.equ PDL, 4             ; length of the presence pulse
.equ COMMANDS, 5        ; thread: commands answered
.equ COMMAND, 8         ; thread: the four bytes of the last one
.equ MEMORY, 64         ; host: 128 bytes, one in each word

; r1 bits left, r2 command bytes left, r3 address, r4 byte being sent
        hi BUS
idle:   waitp BUS, 1
        waitp BUS, 0
        call long               ; anything that is not a reset means nothing before the first one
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
rbit:   waitp BUS, 0
        ld r0, [SAMPLE]
        sync r0
        waitt r0
        in BUS
        call long
        djnz r1, rbit
        swap r7, r7
        andi r7, 0xFF
        st r7, [r3]
        addi r3, 1
        djnz r2, byte
        ld r0, [COMMANDS]
        addi r0, 1
        st r0, [COMMANDS]
        ld r3, [COMMAND+2]      ; the low byte of the address

answer: andi r3, 127
        mov r0, r3
        addi r0, MEMORY
        own r0, r0
        ld r4, [r0]
        ldi r1, 8
tbit:   waitp BUS, 0
        tsti r4, 1
        bnz one
        lo BUS
one:    ld r0, [HOLD]
        sync r0
        waitt r0
        hi BUS
        call long
        shr r4, r4
        djnz r1, tbit
        addi r3, 1
        jmp answer

; returns when the bus is high again. If it stays low, it was a reset
long:   ld r0, [LONG]
        sync r0
        waitp BUS, 1, to
        bz reset
        ret
