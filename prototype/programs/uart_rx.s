; UART receiver 8N1 on pin 3. Bit time at 0x10, one and a half bits minus the reaction time at 0x12.
; Ring of 64 words at 0x100 with the byte in the high half, write index at 0x13.
   ldi   r5, 0
   ld    r0, r5, 0x10
   ld    r2, r5, 0x12
   ldi   r4, 0
   ldi   r3, 0x3f
frame:
   waitp 3, 1
   waitp 3, 0            ; start bit
   sync  r2
   ldi   r1, 8
   ldi   isr, 0
bits:
   waitt r0
   in    3
   djnz  r1, bits
   ldi   r6, 0
   ldih  r6, 1
   add   r6, r4
   st    isr, r6, 0
   addi  r4, 1
   and   r4, r3
   st    r4, r5, 0x13
   signal 0x01           ; event: byte ready
   jmp   frame
