; I2C controller: start, address byte, acknowledge, stop. Both lines are open drain.
; Half of the low time of the clock at 0x30, half of the high time at 0x33, address byte at 0x31, acknowledge to 0x32.
; The high time is counted from the moment the clock is really high, so a target can stretch it.
start:
   ldi   r5, 0
   ld    r0, r5, 0x30
   ld    r2, r5, 0x33
   ld    osr, r5, 0x31
   ldi   r1, 8
   sync  r0
   lo    5, t            ; start condition
   waitt r0
   lo    6, t
   waitt r0
   waitt r0
bits:
   out   5, msb, od
   waitt r0
   z     6
   waitp 6, 1
   sync  r2
   waitt r2
   waitt r0
   lo    6
   waitt r0
   djnz  r1, bits
   z     5
   waitt r0
   z     6
   waitp 6, 1
   sync  r2
   waitt r2
   in    5, msb          ; acknowledge
   st    isr, r5, 0x32
   waitt r0
   lo    6
   lo    5
   waitt r0
   waitt r0
   z     6
   waitp 6, 1
   sync  r0
   waitt r0
   z     5               ; stop condition
   waitt r0
   waitt r0
   jmp   start
