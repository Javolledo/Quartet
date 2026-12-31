; The second timed action replaces the first while it waits: the error `lost`.
        li    r1, 4000
        sync  r1
        hi    uo0, t
        lo    uo0, t
        notify 1
end:    jmp   end
