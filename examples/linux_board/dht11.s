; DHT11 temperature & humidity sensor (Cluster 1, Group 1 [SLOT], Thread 2 + LU1 with dht11.v).
; Waits for host start pulse (line held low >= MIN_START clocks, default 15 ms; Linux dht11 sends 18-20 ms),
; then emits preamble (27 us high, 81 us low, 81 us high), 40 PWM data bits (MSB first), and 54 us low trailer.
.pin DQ, uio3

.equ HUMIDITY,     0            ; host: (hum_int << 8) | hum_dec (hum_dec = 0 for DHT11)
.equ TEMP,         1            ; host: (temp_int << 8) | temp_dec (temp_dec = 0 for DHT11)
.equ MIN_START_LO, 2            ; host: min start-pulse low clocks, low 16 bits (15 ms = 900,000 -> 0xBB80)
.equ MIN_START_HI, 3            ; host: min start-pulse low clocks, high 16 bits (0x000D)
.equ COUNT,        4            ; thread: frames sent

.equ CTRL_ON,      0x0085       ; FABEN | MSB | TXEN
.equ TXC_PRE1,     0x040B       ; 12 bits, tag=0, MORE (3 high = 27 us, 9 low = 81 us)
.equ TXC_PRE2,     0x0408       ; 9 bits, tag=0, MORE  (9 high = 81 us)
.equ TXC_DATA16,   0x041F       ; 16 bits, tag=1, MORE (DHT11 PWM bits)
.equ TXC_DATA8,    0x0417       ; 8 bits, tag=1, MORE  (checksum)
.equ TXC_TRAIL,    0x0005       ; 6 bits, tag=0        (6 low = 54 us, then releases high)

        li r1, CTRL_ON
        st r1, LU.CTRL
        ldi r1, 0
        st r1, [COUNT]

wait_idle:
        waitp DQ, 1
        waitp DQ, 1
wait_fall:
        waitp DQ, 0
        waitp DQ, 0
        now r2                      ; start timestamp (low, high)
        nowh r3
wait_rise:
        waitp DQ, 1
        tstp DQ, 1
        bz wait_rise                ; reject short high spike
        now r0                      ; end timestamp (low, high)
        nowh r1
        ; Compute 32-bit duration = (r1:r0) - (r3:r2)
        cmp r0, r2                  ; n = borrow
        bnn dur_nb
        addi r1, -1
dur_nb: sub r0, r2
        sub r1, r3
        ; Compare duration >= MIN_START (HI:LO)
        ld r2, [MIN_START_LO]
        ld r3, [MIN_START_HI]
        cmp r1, r3
        bn wait_fall                ; dur_hi < min_hi: too short
        bnz send_frame              ; dur_hi > min_hi: valid
        cmp r0, r2
        bn wait_fall                ; dur_lo < min_lo: too short

send_frame:
        ld r0, [HUMIDITY]           ; atomic 16-bit read
        ld r1, [TEMP]
        ; Checksum = (hum_int + hum_dec + temp_int + temp_dec) & 0xFF
        mov r2, r0
        andi r2, 0xFF
        swap r3, r0
        andi r3, 0xFF
        add r2, r3
        mov r3, r1
        andi r3, 0xFF
        add r2, r3
        swap r3, r1
        andi r3, 0xFF
        add r2, r3
        andi r2, 0xFF               ; checksum in r2

        teste LU.TXE
        li r3, TXC_PRE1
        st r3, LU.TXC
        li r3, 0x0E00               ; 0b111_000000000
        st r3, LU.TXD
        waite LU.TXE
        li r3, TXC_PRE2
        st r3, LU.TXC
        li r3, 0x01FF
        st r3, LU.TXD
        waite LU.TXE
        li r3, TXC_DATA16
        st r3, LU.TXC
        st r0, LU.TXD               ; humidity (16 bits)
        waite LU.TXE
        st r1, LU.TXD               ; temperature (16 bits)
        waite LU.TXE
        li r3, TXC_DATA8
        st r3, LU.TXC
        st r2, LU.TXD               ; checksum (8 bits)
        waite LU.TXE
        ldi r3, TXC_TRAIL
        st r3, LU.TXC
        ldi r3, 0
        st r3, LU.TXD               ; 54 us low trailer
busy:   ld r3, LU.STAT
        tsti r3, 1
        bnz busy

        ld r3, [COUNT]
        addi r3, 1
        st r3, [COUNT]
        notify 1
        jmp wait_idle
