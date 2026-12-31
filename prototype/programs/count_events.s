; Counts events. Runs in thread 1. The count is stored at 0x48.
   ldi   r1, 0
   ldi   r5, 0x48
loop:
   waite 0x10
   addi  r1, 1
   st    r1, r5, 0
   jmp   loop
