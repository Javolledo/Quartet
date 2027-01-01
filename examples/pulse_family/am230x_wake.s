; The ear of the AM2302 sensor: a low of at least 2 * HALF clocks, then high, is the order to answer. The partner
; thread, with pulse_out.s, has the answer.
.pin   LINE, uio0
.equ HALF, 0

        ld r0, [HALF]
idle:   waitp LINE, 1
        waitp LINE, 0
        sync r0
        waitp LINE, 1, to
        bnz idle                ; too short
        waitt r0
        waitp LINE, 1, to
        bnz idle
        waitp LINE, 1
        signal PAIR0
        jmp idle
