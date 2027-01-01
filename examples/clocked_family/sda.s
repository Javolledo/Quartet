; An EEPROM SDA2506 of 128 bytes, as the decoder of sigrok reads it. One thread, no line unit, D as an open drain.
; While CE is high, D is taken at each rise of CLK: for a write or an erase the eight data bits, the seven address
; bits and a 1; for a read the address bits and a 0; all with the lowest first. CE falls: a read puts the next bit of
; the byte on D at each fall of CLK; a write stores the byte if D is low and erases it if D is high. The controller
; holds CE low while the part programs.
.pin CE, uio0
.pin CLK, uio1
.pin D, uio2

.equ MEM, 64            ; 128 words

        hi    D
        waitp CE, 1
take:   tstp  CE, 1
        bz    run
        tstp  CLK, 1
        bz    take
        in    D                         ; the last sixteen bits: data low, address high, the control bit at the top
high:   tstp  CLK, 0
        bz    high
        jmp   take

run:    swap  r1, r7
        tsti  r1, 0x80
        bnz   change
        andi  r1, 0x7F
        own   r2, r1
        addi  r2, MEM
        ld    r6, [r2]
        ldi   r4, 8
rise:   tstp  CE, 1
        bnz   free
        tstp  CLK, 1
        bz    rise
fall:   tstp  CE, 1
        bnz   free
        tstp  CLK, 0
        bz    fall
        out   D
        djnz  r4, rise
        waitp CE, 1
free:   hi    D
        jmp   take

change: andi  r1, 0x7F
        own   r2, r1
        addi  r2, MEM
        ldi   r0, 0xFF
        tstp  D, 1
        bnz   store                     ; D high: erase
        mov   r0, r7
        andi  r0, 0xFF
store:  st    r0, [r2]
        ld    r0, [0]
        addi  r0, 1
        st    r0, [0]
        waitp CE, 1
        jmp   take
