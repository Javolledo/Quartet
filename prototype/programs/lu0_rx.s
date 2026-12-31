; Stores 64 words from the receive register of line unit 0 (0x201) at 0x100, one per "word received" event.
   ldi   r5, 0
   ldih  r5, 0x02
   ldi   r4, 0
   ldih  r4, 0x01
   ldi   r1, 64
word:
   waite 0x08
   ld    r0, r5, 1
   st    r0, r4, 0
   addi  r4, 1
   djnz  r1, word
   signal 0x80
end:
   jmp   end
