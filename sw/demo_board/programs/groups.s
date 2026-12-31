; Thread 1, in group 1, tries one thing that belongs to group 0; word 16 of the page says which. Attempts 8
; and 9 are the other side: what is its own works, and a word that is no instruction.
        ld    r1, [16]
        ldi   r3, 0x5A
        cmpi  r1, 1
        bnz   c2
        ldi   r2, 0x20            ; data memory of group 0
        st    r3, [r2]
c2:     cmpi  r1, 2
        bnz   c3
        hi    uio2                ; a pin of group 0
c3:     cmpi  r1, 3
        bnz   c4
        st    r3, LU.CRCL         ; the line unit of group 0
c4:     cmpi  r1, 4
        bnz   c5
        signal PAIR0              ; thread 0, whose mailbox is closed
c5:     cmpi  r1, 5
        bnz   c6
        st    r3, SYS.RUN         ; a register that no thread writes
c6:     cmpi  r1, 6
        bnz   c7
        li    r4, 0x0C0C          ; uio2 and uio3 up through PORT
        st    r4, SYS.PORT
c7:     cmpi  r1, 7
        bnz   c8
        teste LU.TXE              ; a flag of the unit of group 0
c8:     cmpi  r1, 8
        bnz   c9
        li    r2, 0x130
        st    r3, [r2]            ; its own memory, pin and line unit
        hi    uio3
        st    r3, LUX.SEEDL
        ldi   r4, 0
        st    r4, LUX.SEEDH
        st    r3, LUX.CRCL
c9:     cmpi  r1, 9
        bnz   c10
        .word 0x0F00              ; no instruction
c10:    cmpi  r1, 10
        bnz   c11
        signalx SELF0             ; the other cluster: closed, or not there
c11:    cmpi  r1, 11
        bnz   done
        st    r3, PAIR.5          ; the page of the partner is of group 0
done:   notify 1
end:    jmp   end
