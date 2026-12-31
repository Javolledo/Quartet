; Receives 32 words (payload and CRC) from line unit 1, then stores what is left in its CRC register.
   ldi   r5, 0
   ldih  r5, 0x02
   ldi   r4, 0
   ldih  r4, 0x01
   ldi   r1, 32
word:
   waite 0x08
   ld    r0, r5, 3
   st    r0, r4, 0
   addi  r4, 1
   djnz  r1, word
   waite 0x10            ; the line went quiet
   ld    r0, r5, 6
   st    r0, r4, 0
   ld    r0, r5, 7
   st    r0, r4, 1
   signal 0x80
end:
   jmp   end
