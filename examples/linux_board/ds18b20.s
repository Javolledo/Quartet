; DS18B20 1-Wire thermometer device (Cluster 1, Group 0, Thread 0 + LU0 with ds18b20.v).
; Implements Linux w1-gpio + w1_therm commands:
;   ROM:      0xF0 Search ROM, 0xEC Alarm Search, 0x33 Read ROM, 0x55 Match ROM, 0xCC Skip ROM
;   Function: 0x44 Convert T, 0xBE Read Scratchpad, 0x4E Write Scratchpad,
;             0x48 Copy Scratchpad, 0xB8 Recall E2, 0xB4 Read Power Supply (external = 1)
.pin DQ, uio2

; Page 0 of Cluster 1 (1 byte per word for ROM and scratchpad)
.equ ROM,         0             ; 8 words: [0x28, s0..s5, crc8]
.equ PAD,         8             ; 9 words: [temp_l, temp_h, th, tl, cfg, 0xFF, 0x0C, 0x10, crc8]
.equ E2,          17            ; 3 words: shadow EEPROM [th, tl, cfg]
.equ HOST_TEMP,   20            ; host: 16-bit signed temp (1/16 C)
.equ PRES_WAIT,   21            ; clocks to wait after reset release before presence pulse (30 us = 1800)
.equ CONV_LO,     22            ; conversion busy duration low 16 bits (0 = instant)
.equ CONV_HI,     23            ; conversion busy duration high 16 bits
.equ CNT_RESET,   24            ; reset pulses answered
.equ CNT_CONV,    25            ; temperature conversions completed
.equ CNT_READ,    26            ; scratchpad reads started
.equ MATCH_OK,    27            ; scratch

.equ CTRL_IDLE,   0x0080        ; FABEN only (clears TX/RX shifters and buffers)
.equ CTRL_PRES,   0x0081        ; FABEN | TXEN (TXSYNC=0, presence pulse)
.equ CTRL_BYTE,   0x1783        ; TXSYNC | (7<<8) | FABEN | RXEN | TXEN (8-bit slots)
.equ CTRL_SRCH,   0x1283        ; TXSYNC | (2<<8) | FABEN | RXEN | TXEN (3-bit Search ROM triplets)
.equ TXC_PRES,    0x0012        ; 3 bits, tag=1 (3 * 48 us = 144 us presence low)
.equ TXC_BYTE,    0x0007        ; 8 bits, tag=0
.equ TXC_SRCH,    0x0002        ; 3 bits, tag=0
.equ TXE,         1
.equ RXF,         2
.equ EV0,         4

        call latch_temp             ; initialize scratchpad[0..1] and CRC-8 from HOST_TEMP
        li r1, CTRL_BYTE
        st r1, LU.CTRL
        ld r1, LU.RXD               ; drop any unread word and clear LU.RXF
        teste LU.EV0                ; drop any old reset pulse from before a stop

wait_reset:
        waite LU.EV0 | LU.RXF, get
        tsti r7, EV0
        bnz got_reset
        ld r1, LU.RXD               ; drain any unexpected clocks so RXF never overruns
        jmp wait_reset
got_reset:
        waitp DQ, 1
        waitp DQ, 1                 ; wait until master releases reset pulse
        li r1, CTRL_IDLE
        st r1, LU.CTRL
        ld r1, [PRES_WAIT]
        sync r1
        waitt r1                    ; 30 us before presence pulse
        ldi r1, TXC_PRES
        st r1, LU.TXC
        li r1, CTRL_PRES
        st r1, LU.CTRL
        ldi r1, 0
        st r1, LU.TXD               ; pull low for 144 us
pres_busy:
        ld r1, LU.STAT
        tsti r1, 1
        bnz pres_busy
        ldi r1, TXC_BYTE
        st r1, LU.TXC
        li r1, CTRL_BYTE
        st r1, LU.CTRL
        teste LU.RXF | LU.TXE | LU.EV0
        ld r1, LU.RXD               ; clear any unread flag
        ld r1, [CNT_RESET]
        addi r1, 1
        st r1, [CNT_RESET]

; Receive ROM command byte
        call rx_byte
        cmpi r7, 0xCC               ; Skip ROM
        bz func_cmd
        cmpi r7, 0xF0               ; Search ROM
        bz search_rom
        cmpi r7, 0xEC               ; Alarm Search
        bz alarm_search
        cmpi r7, 0x33               ; Read ROM
        bz read_rom
        cmpi r7, 0x55               ; Match ROM
        bz match_rom
        jmp wait_reset

; Alarm Search: participate only if temp_int >= Th or temp_int <= Tl (signed 8-bit).
alarm_search:
        ld r0, [PAD]                ; temp_l
        ld r1, [PAD + 1]            ; temp_h
        ; Whole degrees = (temp_h << 4) | (temp_l >> 4)
        shr r0, r0
        shr r0, r0
        shr r0, r0
        shr r0, r0
        shl r1, r1
        shl r1, r1
        shl r1, r1
        shl r1, r1
        or r0, r1
        andi r0, 0xFF
        ; Convert signed byte to unsigned by XOR 0x80 for unsigned cmp
        ldi r2, 0x80
        xor r0, r2
        ld r1, [PAD + 2]            ; Th
        xor r1, r2
        cmp r0, r1                  ; n = (temp < Th)
        bnn search_rom              ; temp >= Th -> alarm!
        ld r1, [PAD + 3]            ; Tl
        xor r1, r2
        cmp r1, r0                  ; n = (Tl < temp)
        bnn search_rom              ; temp <= Tl -> alarm!
        jmp wait_reset

; Search ROM (0xF0): 64 triplets of (send b, send ~b, read dir_bit).
search_rom:
        ldi r1, TXC_SRCH
        st r1, LU.TXC
        li r1, CTRL_SRCH
        st r1, LU.CTRL
        ldi r0, 0                   ; byte index 0..7
srch_byte:
        mov r2, r0
        own r2, r2
        ld r3, [r2]                 ; ROM byte
        ldi r4, 8                   ; 8 bits LSB first
srch_bit:
        mov r1, r3
        andi r1, 1                  ; b
        mov r2, r1
        addi r2, -1
        andi r2, 1                  ; ~b
        shl r2, r2
        or r2, r1
        addi r2, 4                  ; {1 (released), ~b, b}
        st r2, LU.TXD
        waite LU.RXF | LU.EV0, get
        tsti r7, EV0
        bnz got_reset
        ld r2, LU.RXD
        shr r2, r2
        shr r2, r2
        andi r2, 1                  ; dir_bit
        cmp r2, r1
        bnz wait_reset
        shr r3, r3
        djnz r4, srch_bit
        addi r0, 1
        cmpi r0, 8
        bnz srch_byte
        ldi r1, TXC_BYTE
        st r1, LU.TXC
        li r1, CTRL_BYTE
        st r1, LU.CTRL
        jmp func_cmd

; Read ROM (0x33): send 8 ROM bytes.
read_rom:
        ldi r0, ROM
        ldi r4, 8
        call tx_bytes
        jmp func_cmd

; Match ROM (0x55): receive 8 bytes and compare against ROM.
match_rom:
        ldi r0, ROM
        ldi r4, 8
        ldi r3, 0                   ; mismatch flag
match_lp:
        call rx_byte
        mov r2, r0
        own r2, r2
        ld r1, [r2]
        xor r1, r7
        or r3, r1
        addi r0, 1
        djnz r4, match_lp
        cmpi r3, 0
        bnz wait_reset

; Receive Function command byte
func_cmd:
        call rx_byte
        cmpi r7, 0x44               ; Convert T
        bz cmd_convert
        cmpi r7, 0xBE               ; Read Scratchpad
        bz cmd_read_pad
        cmpi r7, 0x4E               ; Write Scratchpad
        bz cmd_write_pad
        cmpi r7, 0x48               ; Copy Scratchpad
        bz cmd_copy_pad
        cmpi r7, 0xB8               ; Recall E2
        bz cmd_recall
        cmpi r7, 0xB4               ; Read Power Supply (1 = external, leave bus released)
        bz wait_reset
        jmp wait_reset

cmd_convert:
        ld r0, [CONV_LO]
        ld r1, [CONV_HI]
        mov r2, r0
        or r2, r1
        bz conv_instant             ; instant conversion: bus idle = 1 (done)
        ; Queue busy 0 immediately (1-bit words) BEFORE running CRC-8 so the very first read slot sees 0.
        ldi r2, 0
        st r2, LU.TXC
        st r2, LU.TXD
        now r3
        nowh r4
        add r3, r0
        cmp r3, r0
        bnn conv_no_c
        addi r4, 1
conv_no_c:
        add r4, r1
        ; Save end_time in [MATCH_OK] / [MATCH_OK+1] across latch_temp (which uses r0..r4, r6)
        st r3, [MATCH_OK]
        st r4, [MATCH_OK + 1]
        call latch_temp
        ld r1, [CNT_CONV]
        addi r1, 1
        st r1, [CNT_CONV]
        ld r3, [MATCH_OK]
        ld r4, [MATCH_OK + 1]
conv_wait:
        teste LU.EV0 | LU.RXF | LU.TXE, get
        tsti r7, EV0
        bnz got_reset
        tsti r7, RXF
        bz conv_chk_t
        ld r1, LU.RXD               ; drain echoed bits
conv_chk_t:
        now r0
        nowh r1
        cmp r0, r3
        bnn conv_nb
        addi r1, -1
conv_nb:
        sub r1, r4
        bnn conv_done
        tsti r7, TXE
        bz conv_wait
        ldi r1, 0
        st r1, LU.TXD
        jmp conv_wait
conv_done:
        ldi r1, TXC_BYTE
        st r1, LU.TXC
        jmp wait_reset
conv_instant:
        call latch_temp
        ld r1, [CNT_CONV]
        addi r1, 1
        st r1, [CNT_CONV]
        jmp wait_reset

cmd_read_pad:
        ld r1, [CNT_READ]
        addi r1, 1
        st r1, [CNT_READ]
        ldi r0, PAD
        ldi r4, 9
        call tx_bytes
        jmp wait_reset

cmd_write_pad:
        call rx_byte
        st r7, [PAD + 2]            ; Th
        call rx_byte
        st r7, [PAD + 3]            ; Tl
        call rx_byte
        andi r7, 0x60
        addi r7, 0x1F               ; lower 5 bits of config are always 1
        st r7, [PAD + 4]
        call calc_crc
        jmp wait_reset

cmd_copy_pad:
        ld r1, [PAD + 2]
        st r1, [E2]
        ld r1, [PAD + 3]
        st r1, [E2 + 1]
        ld r1, [PAD + 4]
        st r1, [E2 + 2]
        jmp wait_reset

cmd_recall:
        ld r1, [E2]
        st r1, [PAD + 2]
        ld r1, [E2 + 1]
        st r1, [PAD + 3]
        ld r1, [E2 + 2]
        st r1, [PAD + 4]
        call calc_crc
        jmp wait_reset

; Receive 1 byte into r7; abort to got_reset on EV0.
rx_byte:
        waite LU.RXF | LU.EV0, get
        tsti r7, EV0
        bnz got_reset
        ld r7, LU.RXD
        ret

; Transmit r4 bytes starting at page offset r0; drain echoed RXD and abort to got_reset on EV0.
tx_bytes:
        teste LU.TXE
tx_lp:  mov r2, r0
        own r2, r2
        ld r1, [r2]
        st r1, LU.TXD
        addi r0, 1
        addi r4, -1
        bz tx_done
tx_wait:
        waite LU.TXE | LU.RXF | LU.EV0, get
        tsti r7, EV0
        bnz got_reset
        tsti r7, RXF
        bz tx_chk_txe
        ld r1, LU.RXD
tx_chk_txe:
        tsti r7, TXE
        bz tx_wait
        jmp tx_lp
tx_done:
        ret

; Copy HOST_TEMP into PAD[0..1] and recompute CRC-8 into PAD[8].
latch_temp:
        ld r1, [HOST_TEMP]
        mov r2, r1
        andi r2, 0xFF
        st r2, [PAD]
        swap r1, r1
        andi r1, 0xFF
        st r1, [PAD + 1]
; Compute Maxim/Dallas CRC-8 (poly 0x8C, LSB first) of PAD[0..7] -> PAD[8].
calc_crc:
        ldi r0, 0                   ; crc
        ldi r1, PAD
        ldi r4, 8
crc_byte:
        mov r2, r1
        own r2, r2
        ld r3, [r2]
        xor r0, r3
        ldi r6, 8
crc_bit:
        tsti r0, 1
        bz crc_zero
        shr r0, r0
        ldi r2, 0x8C
        xor r0, r2
        jmp crc_nxt
crc_zero:
        shr r0, r0
crc_nxt:
        djnz r6, crc_bit
        addi r1, 1
        djnz r4, crc_byte
        st r0, [PAD + 8]
        ret
