; Pulses pin 1 on event 4. Used to measure how long a thread takes to answer an event.
   lo    1
loop:
   waite 0x10
   hi    1
   lo    1
   jmp   loop
