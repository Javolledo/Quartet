; A timed action asked for after its deadline: the error `late`.
        ldi   r1, 0
        sync  r1
        lo    uo1, t
        notify 1
end:    jmp   end
