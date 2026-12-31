; The same between clusters: thread t signals thread t of the other one.
        waite MAIL1
        signalx SELF0
        waite MAIL0
        notify 1
end:    jmp   end
