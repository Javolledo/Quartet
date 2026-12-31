; Copies pin 3 to pin 1. Used to measure how long a thread takes to answer a pin.
   lo    1
loop:
   waitp 3, 1
   hi    1
   waitp 3, 0
   lo    1
   jmp   loop
