; An EEPROM SDA2506 of 128 bytes, by its data sheet (Siemens, 06.94). One thread, no line unit, D as an open drain.
; While CE is high, each fall of CLK takes the D of just before it, which the data sheet keeps still for 2.5 us on both
; sides: for a write the eight data bits, the seven address bits and a 1; for an erase the address bits and a 1; for a
; read the address bits and a 0; all with the lowest first. These bits stay until others come. When CE falls, D says
; if a 1 is an erase (high) or a write (low), and nothing happens before a whole pulse of CLK: a read puts the next
; bit of the byte on D at the end of each pulse, and a write or an erase begins at the end of the first one. The
; controller holds CE low while the part programs.
.pin CE, uio0
.pin CLK, uio1
.pin D, uio2

.equ MEM, 64            ; 128 words

        ldi   r7, 0                     ; the last sixteen bits: data low, address high, the control bit at the top
        hi    D
idle:   waitp CE, 1
high:   mov   r0, r7
rest:   tstp  CE, 1
        bz    run
        tstp  CLK, 0
        bnz   rest
take:   mov   r7, r0                    ; the bits before, and D as it is now
        in    D
        tstp  CE, 1
        bz    drop
        tstp  CLK, 0
        bz    take
        jmp   high                      ; CLK fell after that D was taken
drop:   mov   r7, r0                    ; CE fell with CLK high: no whole clock, no bit

run:    ldi   r0, 0xFF
        tstp  D, 1
        bnz   chosen                    ; D high: erase
        mov   r0, r7
        andi  r0, 0xFF
chosen: swap  r1, r7
        mov   r2, r1
        andi  r2, 0x7F
        own   r2, r2
        addi  r2, MEM
        ld    r6, [r2]
        ldi   r4, 8
low:    tstp  CE, 1                     ; CLK can still be high from before
        bnz   free
        tstp  CLK, 0
        bz    low
rise:   tstp  CE, 1
        bnz   free
        tstp  CLK, 1
        bz    rise
fall:   tstp  CE, 1
        bnz   free
        tstp  CLK, 0
        bz    fall
        tsti  r1, 0x80
        bnz   change
        out   D
        djnz  r4, rise
        waitp CE, 1
free:   hi    D
        jmp   high

change: st    r0, [r2]
        ld    r0, [0]
        addi  r0, 1
        st    r0, [0]
        jmp   idle
