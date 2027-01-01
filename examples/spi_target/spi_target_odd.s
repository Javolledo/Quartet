; Partner thread for SPI target: holds the 32 odd registers (4 mirrors) in its data page.
; The main thread pre-fetches both even and odd registers at bit 6 and selects at the 8th edge.

loop:   waite MAIL0
        jmp   loop
