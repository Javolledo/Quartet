; DS1307 real-time clock calendar engine (Cluster 0, Group 0, Thread 2).
; Uses SYS.TIMEL/TIMEH (60 MHz) to tick real BCD seconds, minutes, hours (24h and 12h), weekday,
; day-of-month (with month lengths and 2000-2099 leap years), month, and year.
; Publishes atomic 8-byte snapshots into Buffer A (0..7) and Buffer B (0x40..0x47) for i2c_bus.s.

; Page 2 layout (Cluster 0, 0x200..0x2FF):
;   0x00..0x07: Buffer A (sec, min, hour, wday, mday, month, year, ctrl)
;   0x08..0x3F: 56 bytes NVRAM (owned by I2C)
;   0x40..0x47: Buffer B
;   0x50..0x57: Staging buffer (written by i2c_bus.s or host)
;   0x60: ACTIVE  (0x00 or 0x40)
;   0x61: DIRTY   (bitmask bits 0..7 written to staging)
;   0x62: TICK_LO (default 60_000_000 & 0xFFFF = 0x8700)
;   0x63: TICK_HI (default 60_000_000 >> 16   = 0x0393)
;   0x64: TICKS   (seconds ticked counter)
;   0x70..0x77: Working copy of regs 0..7
;   0x78..0x83: Days-in-month table (BCD, Jan..Dec, index 0..11)

.equ BUF_B,       0x40
.equ STAGE,       0x50
.equ ACTIVE,      0x60
.equ DIRTY,       0x61
.equ TICK_LO,     0x62
.equ TICK_HI,     0x63
.equ TICKS,       0x64
.equ WORK,        0x70
.equ MDAYS,       0x78

; r3 next_tick_lo, r4 next_tick_hi, r5 link
        ldi r0, 0
        own r1, r0                  ; copy initial regs 0..7 from Buffer A into WORK
        ldi r2, WORK
        own r2, r2
        ldi r6, 8
init_cp:
        ld r7, [r1]
        st r7, [r2]
        addi r1, 1
        addi r2, 1
        djnz r6, init_cp
        call publish
        call reset_timer

loop:   teste MAIL0                 ;! old MAIL0: merge_dirty returns if DIRTY==0, else applies pending write
        bz check_tick
        call merge_dirty

check_tick:
        now r0
        nowh r1
        cmp r0, r3                  ; n = (now_lo < next_lo) unsigned
        bnn tick_nb
        addi r1, -1
tick_nb:
        sub r1, r4                  ; n = bit 15 of (now_hi - borrow - next_hi)
        bn loop                     ; not due yet

; Drift-free 32-bit advance: next_tick += TICK
        ldi r2, TICK_LO
        own r2, r2
        ld r0, [r2]
        addi r2, 1
        ld r1, [r2]
        add r3, r0
        cmp r3, r0                  ; n = carry
        bnn tick_nc
        addi r4, 1
tick_nc:
        add r4, r1

        ldi r2, WORK
        own r2, r2
        ld r0, [r2]                 ; sec
        tsti r0, 0x80               ; CH (Clock Halt) bit set?
        bnz loop

; Increment BCD calendar by 1 second
        ldi r2, TICKS
        own r2, r2
        ld r1, [r2]
        addi r1, 1
        st r1, [r2]

        call bcd_inc                ; r0 = sec + 1 (BCD)
        cmpi r0, 0x60
        bnz set_sec
        ldi r0, 0
        ldi r2, WORK
        own r2, r2
        st r0, [r2]

        ; Minutes
        addi r2, 1
        ld r0, [r2]
        call bcd_inc
        cmpi r0, 0x60
        bnz set_min
        ldi r0, 0
        st r0, [r2]

        ; Hours (supports 24h bit6=0 and 12h bit6=1)
        addi r2, 1
        ld r0, [r2]
        tsti r0, 0x40
        bnz hour_12
        andi r0, 0x3F
        call bcd_inc
        cmpi r0, 0x24
        bnz set_hour
        ldi r0, 0
        st r0, [r2]
        jmp inc_day
hour_12:
        mov r6, r0
        andi r6, 0x60               ; preserve bit 6 (12h) and bit 5 (PM)
        andi r0, 0x1F
        call bcd_inc
        cmpi r0, 0x12
        bz toggle_pm
        cmpi r0, 0x13
        bnz set_h12
        ldi r0, 1
set_h12:
        or r0, r6
        st r0, [r2]
        jmp done_tick
toggle_pm:
        ldi r1, 0x20
        xor r6, r1
        or r0, r6
        st r0, [r2]
        tsti r6, 0x20               ; toggled PM->AM means midnight
        bnz done_tick
        jmp inc_day

set_sec:
        ldi r2, WORK
        own r2, r2
        st r0, [r2]
        jmp done_tick
set_min:
        st r0, [r2]
        jmp done_tick
set_hour:
        st r0, [r2]
        jmp done_tick

; Weekday (1..7) and Day-of-month
inc_day:
        ldi r2, WORK + 3
        own r2, r2
        ld r0, [r2]                 ; wday
        addi r0, 1
        cmpi r0, 8
        bnz wr_wday
        ldi r0, 1
wr_wday:
        st r0, [r2]

        ; Month -> binary index 0..11 in r6
        addi r2, 2                  ; WORK + 5 (month BCD 0x01..0x12)
        ld r1, [r2]
        mov r6, r1
        cmpi r1, 0x10
        bn m_lt10
        addi r6, -6                 ; BCD 0x10..0x12 -> 10..12
m_lt10: addi r6, -1                 ; 0..11
        ldi r0, MDAYS
        add r0, r6
        own r0, r0
        ld r6, [r0]                 ; max days in BCD
        cmpi r1, 2                  ; February?
        bnz chk_mday
        addi r2, 1                  ; WORK + 6 (year BCD 00..99)
        ld r7, [r2]
        ; Leap year in 2000..2099 iff binary year % 4 == 0: ((tens & 1) << 1) + (units & 3) == 0 (mod 4).
        mov r0, r7
        shr r0, r0
        shr r0, r0
        shr r0, r0
        andi r0, 2
        andi r7, 3
        add r0, r7
        andi r0, 3
        bnz chk_mday
        ldi r6, 0x29                ; leap February
chk_mday:
        ldi r2, WORK + 4
        own r2, r2
        ld r0, [r2]                 ; mday
        call bcd_inc
        cmp r6, r0                  ; n = (max < mday)
        bn roll_month
        st r0, [r2]
        jmp done_tick
roll_month:
        ldi r0, 1
        st r0, [r2]                 ; mday = 01
        addi r2, 1                  ; WORK + 5 (month)
        ld r0, [r2]
        call bcd_inc
        cmpi r0, 0x13
        bnz set_month
        ldi r0, 1
        st r0, [r2]
        addi r2, 1                  ; WORK + 6 (year)
        ld r0, [r2]
        call bcd_inc
        cmpi r0, 0xA0               ; 0x99 + 1 BCD -> 0xA0
        bnz set_year
        ldi r0, 0
set_year:
        st r0, [r2]
        jmp done_tick
set_month:
        st r0, [r2]

done_tick:
        call publish
        jmp loop

; Merge staged writes (0x50..0x57) marked in DIRTY into WORK, publish, clear DIRTY.
; Note: does not use call inside so r5 stays intact; jumps to publish/reset_timer inline via tail or register.
merge_dirty:
        ldi r2, DIRTY
        own r2, r2
        ld r6, [r2]
        cmpi r6, 0
        bz merge_ret
        mov r7, r6                  ; bit 0 = seconds written -> reset tick countdown
        ldi r0, STAGE
        own r0, r0
        ldi r1, WORK
        own r1, r1
m_loop: tsti r6, 1
        bz m_skip
        ld r2, [r0]
        st r2, [r1]
m_skip: addi r0, 1
        addi r1, 1
        shr r6, r6
        bnz m_loop
        tsti r7, 1
        bz m_pub
        ; Reset countdown chain: next_tick = now + TICK
        now r3
        nowh r4
        ldi r2, TICK_LO
        own r2, r2
        ld r0, [r2]
        addi r2, 1
        ld r1, [r2]
        add r3, r0
        cmp r3, r0
        bnn m_nc
        addi r4, 1
m_nc:   add r4, r1
m_pub:  ; Publish WORK into inactive buffer, flip ACTIVE, then clear DIRTY.
        ldi r2, ACTIVE
        own r2, r2
        ld r0, [r2]
        ldi r1, BUF_B
        xor r0, r1                  ; inactive buffer offset (0x00 or 0x40)
        mov r6, r0
        own r0, r0
        ldi r1, WORK
        own r1, r1
        ldi r7, 8
m_cp:   ld r2, [r1]
        st r2, [r0]
        addi r0, 1
        addi r1, 1
        djnz r7, m_cp
        ldi r2, ACTIVE
        own r2, r2
        st r6, [r2]
        addi r2, 1                  ; DIRTY
        ldi r0, 0
        st r0, [r2]
merge_ret:
        ret

; Copy WORK (0x70..0x77) into inactive buffer and atomically flip ACTIVE.
publish:
        ldi r2, ACTIVE
        own r2, r2
        ld r0, [r2]
        ldi r1, BUF_B
        xor r0, r1
        mov r6, r0
        own r0, r0
        ldi r1, WORK
        own r1, r1
        ldi r7, 8
p_cp:   ld r2, [r1]
        st r2, [r0]
        addi r0, 1
        addi r1, 1
        djnz r7, p_cp
        ldi r2, ACTIVE
        own r2, r2
        st r6, [r2]
        ret

; Set next_tick (r4:r3) = now + TICK.
reset_timer:
        now r3
        nowh r4
        ldi r2, TICK_LO
        own r2, r2
        ld r0, [r2]
        addi r2, 1
        ld r1, [r2]
        add r3, r0
        cmp r3, r0
        bnn rt_nc
        addi r4, 1
rt_nc:  add r4, r1
        ret

; Increment BCD value in r0 by 1 (low nibble 0..9 -> 0..9, wraps 9 -> +6). Preserves r2, r3, r4, r6.
bcd_inc:
        addi r0, 1
        mov r1, r0
        andi r1, 0x0F
        cmpi r1, 10
        bn bcd_ok
        addi r0, 6
bcd_ok: ret
