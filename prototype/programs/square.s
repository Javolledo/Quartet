; Square wave on pin 1, 100 clocks per half period. Loaded into a halted thread by the reload test.
   ldi   r0, 100
   sync  r0
loop:
   hi    1, t
   waitt r0
   lo    1, t
   waitt r0
   jmp   loop
