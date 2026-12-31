; Sends one Ethernet frame through line unit 0: 4 words of preamble and start pattern, 30 of payload and the CRC.
; The control word at 0x204 travels with the next data word: bit 0 = count in the CRC, bit 4 = send CRC, bit 5 = high half.
   ldi   r5, 0
   ldih  r5, 0x02
   ldi   r4, 0
   ldi   r1, 4
head:
   ld    r0, r4, 0
   st    r0, r5, 0
   addi  r4, 1
   waite 0x04
   djnz  r1, head
   ldi   r2, 0x01
   st    r2, r5, 4       ; from the next word on, the CRC counts
   ldi   r1, 30
body:
   ld    r0, r4, 0
   st    r0, r5, 0
   addi  r4, 1
   waite 0x04
   djnz  r1, body
   ldi   r2, 0x10
   st    r2, r5, 4
   st    r0, r5, 0       ; CRC, low half
   waite 0x04
   ldi   r2, 0x30
   st    r2, r5, 4
   st    r0, r5, 0       ; CRC, high half
   waite 0x04
   signal 0x40
end:
   jmp   end
