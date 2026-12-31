; Waits with a limit. After such a wait, z = 1 means that the time ran out.
; Results: 0x40 = 1 if the pin wait ran out, 0x41 = clocks spent,
; 0x42 = 1 if the event wait ran out, 0x43 = clocks spent, 0x44 = 1 if a wait for an event that does arrive ran out.
   ldi   r5, 0x40
   ldi   r0, 200
   sync  r0
   now   r1
   waitp 3, 1, to        ; pin 3 stays low
   bz    pin_out
   ldi   r2, 0
   jmp   pin_done
pin_out:
   ldi   r2, 1
pin_done:
   now   r3
   sub   r3, r1
   st    r2, r5, 0
   st    r3, r5, 1
   sync  r0
   now   r1
   waite 0x01, to        ; nobody raises event 0
   bz    ev_out
   ldi   r2, 0
   jmp   ev_done
ev_out:
   ldi   r2, 1
ev_done:
   now   r3
   sub   r3, r1
   st    r2, r5, 2
   st    r3, r5, 3
   sync  r0
   signal 0x02
   waite 0x02, to
   bz    ev2_out
   ldi   r2, 0
   jmp   ev2_done
ev2_out:
   ldi   r2, 1
ev2_done:
   st    r2, r5, 4
end:
   jmp   end
