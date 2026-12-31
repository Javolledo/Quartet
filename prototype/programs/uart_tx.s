; UART transmitter, 8N1. Bit time in clocks at 0x10, byte at 0x11.
; Every edge is a timed pin action, so the bit time is exact whatever the other threads do.
   ldi   r5, 0
   ld    r0, r5, 0x10
   sync  r0
frame:
   ld    osr, r5, 0x11
   ldi   r1, 8
   lo    0, t            ; start bit
   waitt r0
bits:
   out   0, t            ; LSB first
   waitt r0
   djnz  r1, bits
   hi    0, t            ; stop bit
   waitt r0
   jmp   frame
