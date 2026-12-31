; Data mover: on event 1 copies three words to the free bank, adds a timestamp, publishes the bank and raises event 7.
   ldi   r5, 0
   ldi   r4, 0x80
loop:
   waite 0x02
   now   r1
   st    r1, r4, 0
   ldi   r3, 0x40
   ldi   r2, 3
copy:
   ld    r0, r3, 0
   st    r0, r4, 1
   addi  r3, 1
   addi  r4, 1
   djnz  r2, copy
   addi  r4, -3
   st    r4, r5, 0x3f    ; address of the valid bank
   signal 0x80           ; interrupt to the host
   ldi   r0, 0x10
   xor   r4, r0          ; swap banks
   jmp   loop
