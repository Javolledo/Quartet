; Streams 64 words from 0x000 to the transmit register of line unit 0 (0x200), one per "transmit buffer empty" event.
   ldi   r5, 0
   ldih  r5, 0x02
   ldi   r4, 0
   ldi   r1, 64
word:
   ld    r0, r4, 0
   st    r0, r5, 0
   addi  r4, 1
   waite 0x04
   djnz  r1, word
   signal 0x40
end:
   jmp   end
