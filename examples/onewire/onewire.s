; 1-Wire: runs one transaction that the host left in the page: an optional reset, then bytes. Every byte is sent and
; read back in place, so a byte to read is sent as 0xFF. A whole transaction on the chip keeps the times between
; bytes independent of the host computer.
.equ GO, 0              ; host: number of the last transaction asked for
.equ DONE, 1            ; thread: number of the last one finished
.equ FLAGS, 2           ; host: RESET, RESET_FAST
.equ COUNT, 3           ; host: bytes
.equ FAST_FROM, 4       ; host: first byte at overdrive speed, COUNT for none
.equ PRESENCE, 5        ; thread: the eight samples after the reset pulse
.equ DIV, 6             ; unit and sample point of a slot, at standard speed and at overdrive
.equ MID, 7
.equ DIV_FAST, 8
.equ MID_FAST, 9
.equ RDIV, 10           ; the same for the reset pulse
.equ RMID, 11
.equ RDIV_FAST, 12
.equ RMID_FAST, 13
.equ SETTLE, 14         ; clocks of released bus before a reset pulse
.equ BUFFER, 64
.equ RESET, 1
.equ RESET_FAST, 2
.equ RESET_WORD, 0xFF00 ; eight units low, eight released
.equ RESET_TXC, 16 - 1 | 16     ; 16 bits, tag 0: one unit per bit
.equ BYTE_TXC, 8 - 1
.equ ANSWER, 0x02       ; sample one unit after the release: low is a presence pulse
.equ RELEASED, 0x80     ; sample seven units after the release: high again

; r0 flags, r3 byte number, r4 number of the transaction
        ldi r4, 0
        teste LU.RXF|LU.TXE

loop:   ld r1, [GO]
        cmp r1, r4
        bz loop
        mov r4, r1
last:   ld r1, LU.STAT
        tsti r1, 1              ; the end of the pulse before: the divider must not change inside a unit
        bnz last
        ld r0, [FLAGS]
        tsti r0, RESET
        bz data

        ld r1, [SETTLE]
        sync r1
        waitt r1
        ld r1, [RDIV]
        ld r2, [RMID]
        tsti r0, RESET_FAST
        bz slow_reset
        ld r1, [RDIV_FAST]
        ld r2, [RMID_FAST]
slow_reset:
        st r1, LU.DIV
        st r2, LU.MID
        ldi r1, RESET_TXC
        st r1, LU.TXC
        li r1, RESET_WORD
        st r1, LU.TXD
        waite LU.RXF
        ld r1, LU.RXD           ; while the pulse was low
        waite LU.RXF
        ld r1, LU.RXD
        st r1, [PRESENCE]
        tsti r1, ANSWER         ; nobody pulled the bus: send no slot
        bnz done
        tsti r1, RELEASED       ; the bus never came back up
        bz done

data:   ldi r3, 0
next:   ld r1, LU.STAT
        tsti r1, 1              ; the divider must not change inside a slot
        bnz next
        ld r1, [COUNT]
        cmp r3, r1
        bz done
        ldi r1, BYTE_TXC
        st r1, LU.TXC
        ld r1, [DIV_FAST]
        ld r2, [MID_FAST]
        ld r0, [FAST_FROM]
        cmp r3, r0
        bnn speed               ; n: the byte is before FAST_FROM
        ld r1, [DIV]
        ld r2, [MID]
speed:  st r1, LU.DIV
        st r2, LU.MID
        mov r1, r3
        addi r1, BUFFER
        own r1, r1
        ld r2, [r1]
        st r2, LU.TXD
        waite LU.RXF
        ld r2, LU.RXD
        st r2, [r1]
        addi r3, 1
        jmp next

done:   st r4, [DONE]
        jmp loop
