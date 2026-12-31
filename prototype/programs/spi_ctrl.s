; SPI mode 0 controller made only of thread instructions, 20 clocks per bit: 3 MHz.
; Sample period in clocks at 0x20, command word at 0x21, three words stored from 0x40.
   ldi   r5, 0
   ld    r0, r5, 0x20
   lo    1               ; mode 0: the clock rests low
   sync  r0
sample:
   waitt r0
   ldi   r4, 0x40
   ldi   r3, 3
   ld    osr, r5, 0x21
   lo    4               ; chip select
word:
   ldi   r1, 16
bits:
   out   2, msb
   hi    1               ; clock up
   in    3, msb
   lo    1               ; clock down
   djnz  r1, bits
   st    isr, r4, 0
   addi  r4, 1
   djnz  r3, word
   hi    4
   signal 0x02           ; event: sample ready
   jmp   sample
