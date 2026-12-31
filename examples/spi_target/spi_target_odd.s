; Helper thread for fast SPI target: handles odd register addresses (A0 = 1) in parallel.
; Wakes on LU.EV0 (bit 6 of command byte) and writes reg[2k+1] to LU.TXD if MOSI (A0) is 1.

.pin MOSI, ui4

loop:   waite LU.EV0
        ld    r0, LU.RXD
        own   r2, r0
        ld    r3, [r2]
        tstp  MOSI, 1
        bz    loop
        st    r3, LU.TXD
        jmp   loop
