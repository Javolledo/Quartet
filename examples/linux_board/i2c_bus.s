; Three I2C targets on one bus (Cluster 0, Group 0, Thread 0 + LU0 with examples/i2c/target_unit.v):
;   0x48  LM75 thermometer   (reg 0 Temp 16-bit RO, reg 1 Conf 8-bit RW, reg 2 Thyst 16-bit RW, reg 3 Tos 16-bit RW)
;   0x50  AT24 / 24C02 EEPROM (256 bytes at 0x100..0x1FF, 8-byte page wrap on write, 256-byte wrap on read)
;   0x68  DS1307 RTC + NVRAM  (64 bytes at 0x200..0x23F, double-buffered time 0..7 synced with Thread 2)
;
; Never stretches SCL. Tolerates arbitrary i2c-gpio software jitter and 50 ns spikes (filtered in target_unit.v).
.pin SCL, uio1

; Page 0 (0x000..0x0FF): bus state and LM75 registers
.equ ADDR_LM75,       0         ; host: 0x48
.equ ADDR_AT24,       1         ; host: 0x50
.equ ADDR_DS1307,     2         ; host: 0x68
.equ DEV_SEL,         3         ; active device: 0 none, 1 LM75, 2 AT24, 3 DS1307
.equ PTR_LM75,        4         ; LM75 register pointer (0..3)
.equ PTR_AT24,        5         ; 24C02 byte pointer (0..255)
.equ PTR_DS1307,      6         ; DS1307 register pointer (0..63)
.equ LM75_BYTE,       7         ; 0 high byte next, 1 low byte next
.equ LM75_SNAP,       8         ; atomic 16-bit snapshot for LM75 read or write
.equ RTC_SNAP,        9         ; 0x00 or 0x40, latched DS1307 read buffer offset
.equ RTC_LOCAL_DIRTY, 10        ; bitmask of DS1307 regs 0..7 written in current transfer
.equ COUNT_LM75,      11        ; LM75 register writes completed
.equ COUNT_AT24,      12        ; 24C02 bytes written
.equ COUNT_DS1307,    13        ; DS1307 bytes written
.equ LM75_REGS,       16        ; 4 words: 16=Temp, 17=Conf, 18=Thyst, 19=Tos

; Page 2 (0x200..0x2FF) shared with Thread 2 (rtc_ds1307.s, same Group 0)
.equ RTC_STAGE_OFF,   0x50      ; 0x250..0x257: staging buffer for I2C writes to regs 0..7
.equ RTC_ACTIVE_OFF,  0x60      ; 0x260: 0x00 (buf A) or 0x40 (buf B)
.equ RTC_DIRTY_OFF,   0x61      ; 0x261: dirty mask handed off to Thread 2

.equ LISTEN,          0x07C4    ; CTRL: START and STOP only (TXEN=0 drops any byte from before a stop)
.equ BYTES,           0x07C7    ; CTRL: 8-bit RX
.equ NINES,           0x08C7    ; CTRL: 9-bit RX while sending (9th bit is controller ACK/NACK)
.equ ACKNOWLEDGE,     0x10      ; TXC: 1 bit, tag 1
.equ DATA,            0x28      ; TXC: 9 bits, tag 2
.equ TXE,             1
.equ RXF,             2
.equ START,           4

; r0 pointer, r1 scratch, r2 address, r3 device (1..3), r4 zero, r5 link, r6 TX word, r7 flags/byte
        ldi r4, 0
        st r4, [DEV_SEL]
        st r4, [PTR_LM75]
        st r4, [PTR_AT24]
        st r4, [PTR_DS1307]
        st r4, [RTC_LOCAL_DIRTY]

        li r1, LISTEN
        st r1, LU.CTRL
        teste LU.EV0 | LU.EV1 | LU.RXF      ; throw away flags raised while the thread was stopped
sleep:  waite LU.EV0 | LU.EV1, get
        tsti r7, START
        bz sleep

        li r1, BYTES
        st r1, LU.CTRL
addressed:
        teste LU.RXF
        ld r1, LU.RXD
        ldi r1, ACKNOWLEDGE
        st r1, LU.TXC
        st r4, [DEV_SEL]
        waite LU.RXF | LU.EV0 | LU.EV1, get
        cmpi r7, RXF
        bnz condition
        ld r7, LU.RXD
        shr r1, r7                  ; 7-bit address
        ld r2, [ADDR_LM75]
        cmp r1, r2
        bz hit_lm75
        ld r2, [ADDR_AT24]
        cmp r1, r2
        bz hit_at24
        ld r2, [ADDR_DS1307]
        cmp r1, r2
        bz hit_rtc
        jmp stopped

hit_lm75:
        ldi r3, 1
        ld r0, [PTR_LM75]
        jmp matched
hit_at24:
        ldi r3, 2
        ld r0, [PTR_AT24]
        jmp matched
hit_rtc:
        ldi r3, 3
        ld r0, [PTR_DS1307]
matched:
        st r4, LU.TXD               ; acknowledge the address
        st r3, [DEV_SEL]
        tsti r7, 1
        bnz sending

; Write transfer: first byte is the register or memory pointer.
        st r4, [LM75_BYTE]
        st r4, [RTC_LOCAL_DIRTY]
        call byte
        cmpi r3, 1
        bz set_lm75_ptr
        cmpi r3, 2
        bz set_at24_ptr
        andi r7, 0x3F
        mov r0, r7
        st r0, [PTR_DS1307]
        jmp store
set_lm75_ptr:
        andi r7, 3
        mov r0, r7
        st r0, [PTR_LM75]
        jmp store
set_at24_ptr:
        mov r0, r7
        st r0, [PTR_AT24]

store:  call byte
        cmpi r3, 2
        bz wr_at24
        cmpi r3, 3
        bz wr_rtc

; LM75 write: reg 0 is read-only, reg 1 is 1 byte, regs 2 and 3 are 2 bytes big-endian.
        cmpi r0, 0
        bz wr_lm75_ro
        cmpi r0, 1
        bz wr_lm75_conf
        ld r1, [LM75_BYTE]
        cmpi r1, 0
        bnz wr_lm75_lo
        swap r1, r7
        st r1, [LM75_SNAP]
        ldi r1, 1
        st r1, [LM75_BYTE]
        jmp store
wr_lm75_lo:
        ld r1, [LM75_SNAP]
        or r1, r7
        mov r2, r0
        addi r2, LM75_REGS
        st r1, [r2]
        st r4, [LM75_BYTE]
        jmp wr_lm75_cnt
wr_lm75_conf:
        st r7, [LM75_REGS + 1]
wr_lm75_cnt:
        ld r1, [COUNT_LM75]
        addi r1, 1
        st r1, [COUNT_LM75]
wr_lm75_ro:
        jmp store

; 24C02 write: 1 byte per word in Page 1 (0x100..0x1FF), wraps within 8-byte page.
wr_at24:
        mov r2, r0
        ldih r2, 1
        st r7, [r2]
        mov r1, r0
        andi r1, 0xF8
        addi r0, 1
        andi r0, 7
        or r0, r1
        st r0, [PTR_AT24]
        ld r1, [COUNT_AT24]
        addi r1, 1
        st r1, [COUNT_AT24]
        jmp store

; DS1307 write: regs 0..7 staged to 0x250..0x257 for atomic commit; regs 8..63 direct to NVRAM.
wr_rtc: cmpi r0, 8
        bn wr_rtc_time
        mov r2, r0
        ldih r2, 2
        st r7, [r2]
        jmp wr_rtc_next
wr_rtc_time:
        mov r2, r0
        addi r2, RTC_STAGE_OFF
        ldih r2, 2
        st r7, [r2]
        ldi r1, 1
        mov r2, r0
wr_rtc_bit:
        cmpi r2, 0
        bz wr_rtc_mark
        shl r1, r1
        addi r2, -1
        jmp wr_rtc_bit
wr_rtc_mark:
        ld r2, [RTC_LOCAL_DIRTY]
        or r2, r1
        st r2, [RTC_LOCAL_DIRTY]
wr_rtc_next:
        addi r0, 1
        andi r0, 0x3F
        st r0, [PTR_DS1307]
        ld r1, [COUNT_DS1307]
        addi r1, 1
        st r1, [COUNT_DS1307]
        jmp store

; Receives one byte into r7 and acknowledges it.
byte:   waite LU.RXF | LU.EV0 | LU.EV1, get
        cmpi r7, RXF
        bnz condition
        st r4, LU.TXD
eighth: tstp SCL, 0
        bnz low
        teste LU.EV0 | LU.EV1, get
        bz eighth
        jmp condition
low:    tstp SCL, 0
        bz eighth
        teste LU.EV0 | LU.EV1, get
        bnz condition
        ld r7, LU.RXD
        ret

; START or STOP: commit any staged DS1307 time writes, then continue.
condition:
        li r1, BYTES
        st r1, LU.CTRL
        ld r1, LU.RXD
        ld r1, [RTC_LOCAL_DIRTY]
        cmpi r1, 0
        bz cond_done
        ldi r2, RTC_DIRTY_OFF
        ldih r2, 2
        st r1, [r2]
        st r4, [RTC_LOCAL_DIRTY]
        signal FAR0                 ; wake Thread 2 (0 XOR 2 = 2)
cond_done:
        tsti r7, START
        bnz addressed
stopped:
        waite LU.RXF | LU.EV0 | LU.EV1, get
        tsti r7, START
        bnz addressed
        ld r1, LU.RXD
        jmp stopped

; Read transfer: prepare first byte while ACK clock runs.
sending:
        ldi r1, DATA
        st r1, LU.TXC
        li r1, NINES
        st r1, LU.CTRL
        teste LU.TXE
        cmpi r3, 1
        bz snap_lm75
        cmpi r3, 3
        bz snap_rtc
        jmp snap_done
snap_lm75:
        st r4, [LM75_BYTE]
        mov r2, r0
        addi r2, LM75_REGS
        ld r1, [r2]
        st r1, [LM75_SNAP]
        jmp snap_done
snap_rtc:
        ldi r2, RTC_DIRTY_OFF
        ldih r2, 2
wait_rtc_sync:
        ld r1, [r2]
        cmpi r1, 0
        bnz wait_rtc_sync
        ldi r2, RTC_ACTIVE_OFF
        ldih r2, 2
        ld r1, [r2]
        st r1, [RTC_SNAP]
snap_done:
        call fetch
        waitp SCL, 0
        waitp SCL, 0
        teste LU.EV0 | LU.EV1, get
        bnz condition
        st r6, LU.TXD
sized:  ld r1, LU.STAT
        swap r1, r1
        andi r1, 15
        bnz taken
        teste LU.EV0 | LU.EV1, get
        bz sized
        jmp condition
taken:  li r1, BYTES
        st r1, LU.CTRL
        call fetch
        waite LU.TXE | LU.EV0 | LU.EV1, get
        cmpi r7, TXE
        bnz condition
        st r6, LU.TXD
        waite LU.RXF | LU.EV0 | LU.EV1, get
        cmpi r7, RXF
        bnz condition
        ld r1, LU.RXD
        tsti r1, 1
        bnz refused
        li r1, NINES
        st r1, LU.CTRL
        jmp sized
refused:
        cmpi r3, 2
        bz ref_at24
        cmpi r3, 3
        bz ref_rtc
        jmp stopped
ref_at24:
        addi r0, -1
        andi r0, 0xFF
        st r0, [PTR_AT24]
        jmp stopped
ref_rtc:
        addi r0, -1
        andi r0, 0x3F
        st r0, [PTR_DS1307]
        jmp stopped

; Prepares next TX byte in r6 (shifted left 1, bit 0 = 1) and advances pointer.
fetch:  cmpi r3, 1
        bz f_lm75
        cmpi r3, 2
        bz f_at24
        cmpi r0, 8
        bn f_rtc_time
        mov r2, r0
        ldih r2, 2
        ld r6, [r2]
        jmp f_rtc_adv
f_rtc_time:
        ld r2, [RTC_SNAP]
        add r2, r0
        ldih r2, 2
        ld r6, [r2]
f_rtc_adv:
        addi r0, 1
        andi r0, 0x3F
        st r0, [PTR_DS1307]
        jmp f_pack
f_at24: mov r2, r0
        ldih r2, 1
        ld r6, [r2]
        addi r0, 1
        andi r0, 0xFF
        st r0, [PTR_AT24]
        jmp f_pack
f_lm75: cmpi r0, 1
        bz f_lm75_conf
        ld r1, [LM75_BYTE]
        cmpi r1, 0
        bnz f_lm75_lo
        ld r6, [LM75_SNAP]
        swap r6, r6
        ldi r1, 1
        st r1, [LM75_BYTE]
        jmp f_pack
f_lm75_lo:
        ld r6, [LM75_SNAP]
        st r4, [LM75_BYTE]
        jmp f_pack
f_lm75_conf:
        ld r6, [LM75_REGS + 1]
f_pack: andi r6, 0xFF
        shl r6, r6
        addi r6, 1
        ret
