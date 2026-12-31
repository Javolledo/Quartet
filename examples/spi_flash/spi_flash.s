; W25Q-compatible SPI boot-flash target (modes 0 and 3).
; Commands: 9Fh (JEDEC ID), 05h (Status), 06h (WREN), 04h (WRDI),
;           03h (Read), 0Bh (Fast Read, 8 dummy clocks), 02h (Page Program), 20h (Sector Erase).
; Data page [0..31]:
;   [0] STATUS (bit0=BUSY, bit1=WEL)  [1] BUSY_CLKS  [2] IMG_BASE  [3] IMG_WORDS
;   [4] IMG_END  [5] TXC_8  [6] TXC_16  [7] TXC_8_ARM  [8] TXC_16_ARM
;   [9] READ_COUNT  [10] WR_COUNT  [11] LOG_IDX  [12] LAST_CMD  [16..31] read-addr log
; Image packed big-endian (2 bytes/word) at [IMG_BASE .. IMG_END-1].

.pin MOSI, ui4
.equ EV_RXF, 2
.equ EV_CS_RISE, 8
.equ TXC_XOR, 0            ; nonzero only for negative control

        ld    r0, [6]      ; apply TXC_XOR to TXC_16 (negative control only)
        li    r1, TXC_XOR
        xor   r0, r1
        st    r0, [6]

idle:   ld    r0, [5]      ; reset tag[2]=0, 8-bit TXC before next command
        st    r0, LU.TXC
        ld    r0, LU.RXD   ; clear both RXF and rfull from any prior ignored byte
        waite LU.RXF
        ld    r0, LU.RXD   ; command opcode
        teste LU.EV1       ; drop stale CS-rise from any prior truncated command

        ld    r1, [0]      ; update BUSY from hardware deadline timer
        tsti  r1, 1
        bz    not_busy
        bndue not_busy
        ldi   r1, 0
        st    r1, [0]
not_busy:
        cmpi  r0, 0x05     ; Read Status works even while BUSY
        bz    cmd_rdsr
        tsti  r1, 1
        bnz   wait_cs

        cmpi  r0, 0x0B
        bz    cmd_fread
        cmpi  r0, 0x03
        bz    cmd_read
        cmpi  r0, 0x9F
        bz    cmd_rdid
        cmpi  r0, 0x06
        bz    cmd_wren
        cmpi  r0, 0x04
        bz    cmd_wrdi
        cmpi  r0, 0x02
        bz    cmd_pp
        cmpi  r0, 0x20
        bz    cmd_se
        jmp   wait_cs

; --- 05h: Read Status Register-1 ---
cmd_rdsr:
        st    r1, LU.TXD
rdsr_lp:
        waite LU.TXE | LU.EV1, get
        tsti  r7, EV_CS_RISE
        bnz   idle
        st    r1, LU.TXD
        jmp   rdsr_lp

; --- 9Fh: JEDEC ID (EF 40 17) ---
cmd_rdid:
        ld    r2, [6]      ; TXC_16
        st    r2, LU.TXC
        li    r3, 0xEF40
        st    r3, LU.TXD
        ld    r2, [5]      ; TXC_8
        st    r2, LU.TXC
        ldi   r3, 0x17
        st    r3, LU.TXD
        jmp   wait_cs

; --- 06h / 04h: Write Enable / Disable ---
cmd_wren:
        ldi   r1, 2
        jmp   set_st
cmd_wrdi:
        ldi   r1, 0
set_st: st    r1, [0]
        jmp   wait_cs

; --- 03h: Read Data (1-bit-early address on byte 3, then 16-bit streaming) ---
cmd_read:
        call  rx_byte      ; A23..16
        bz    idle
        call  rx_byte      ; A15..8
        bz    idle
        ld    r2, [8]      ; TXC_16_ARM: arm tag[2]=1 for byte 3
        st    r2, LU.TXC
        mov   r4, r3       ; save A[15:8] for read log
        swap  r1, r3
        shr   r1, r1       ; A[15:8] << 7 (word offset)
        call  mod_words
        ld    r0, [2]      ; IMG_BASE
        add   r0, r1
        ld    r6, [4]      ; IMG_END

        ; Critical path from bit 6 of byte 3:
        waite LU.RXF | LU.EV1, get
        tsti  r7, EV_CS_RISE
        bnz   idle
        ld    r1, LU.RXD   ; A[7:1] (0..127)
        add   r1, r0
        cmp   r1, r6
        bn    rd03_ok
        ld    r3, [3]
        sub   r1, r3
rd03_ok:
        ld    r3, [r1]     ; {mem[2k], mem[2k+1]}
        tstp  MOSI, 1      ; A0 is already stable on MOSI
        bnz   rd03_odd
        st    r3, LU.TXD
        ld    r2, LU.RXD
        shl   r2, r2
        jmp   rd_start
rd03_odd:
        ld    r0, [7]      ; TXC_8_ARM: push odd byte immediately
        st    r0, LU.TXC
        st    r3, LU.TXD
        ld    r2, LU.RXD
        shl   r2, r2
        addi  r2, 1
        jmp   rd_start

; --- 0Bh: Fast Read (8 dummy clocks, then 16-bit streaming up to 5.56 MHz) ---
cmd_fread:
        call  rx_byte      ; A23..16 (ignored)
        bz    idle
        call  rx_byte      ; A15..8
        bz    idle
        mov   r4, r3
        waite LU.RXF | LU.EV1, get
        tsti  r7, EV_CS_RISE
        bnz   idle
        ld    r2, LU.RXD   ; A7..0
        ld    r3, [8]      ; TXC_16_ARM: arm tag[2]=1 immediately at start of dummy byte
        st    r3, LU.TXC
        swap  r1, r4
        or    r1, r2
        shr   r1, r1       ; word offset
        ld    r7, [3]      ; inline mod_words to fit inside 8 dummy clocks
fr_mod: cmp   r1, r7
        bn    fr_mok
        sub   r1, r7
        jmp   fr_mod
fr_mok: ld    r0, [2]
        add   r1, r0
        ld    r6, [4]
        ld    r3, [r1]
        tsti  r2, 1
        bnz   rd_odd_tx
        st    r3, LU.TXD
        jmp   rd_start
rd_odd_tx:
        ld    r0, [7]      ; TXC_8_ARM
        st    r0, LU.TXC
        st    r3, LU.TXD

; Shared read streaming: pre-load word 1 with TXC_16 (tag[2]=0), log addr, stream 16-bit
rd_start:
        ld    r0, [6]      ; TXC_16 (tag[2]=0) for word 1 and rd16 streaming
        st    r0, LU.TXC
        call  inc_w
        ld    r3, [r1]
        st    r3, LU.TXD   ; pre-load word 1 into tbuf
        teste LU.TXE       ; clear TXE from word 0 load before entering rd16
        call  inc_w
        swap  r4, r4
        or    r4, r2
        ld    r3, [11]     ; LOG_IDX (also total read count)
        mov   r0, r3
        andi  r0, 15
        addi  r0, 16
        own   r0, r0
        st    r4, [r0]
        addi  r3, 1
        st    r3, [11]
        ld    r5, [2]      ; IMG_BASE for fast wrap in rd16

; Tight 16-bit streaming loop: 10 instructions (40 clocks / 16 bits)
rd16:   waite LU.TXE | LU.EV1, get
        tsti  r7, EV_CS_RISE
        bnz   idle
        ld    r3, [r1]
        teste LU.EV1       ; do not write TXD if CS already rose
        bnz   idle
        st    r3, LU.TXD
        addi  r1, 1
        cmp   r1, r6
        bn    rd16
        mov   r1, r5
        jmp   rd16

; --- 20h: Sector Erase (erases RAM image to 0xFFFF, answers 05h BUSY=1 while erasing) ---
cmd_se: tsti  r1, 2
        bz    wait_cs
        call  rx_addr
        bz    idle
        waite LU.EV1
        ld    r1, [2]
        ld    r4, [3]
        li    r3, 0xFFFF
se_lp:  st    r3, [r1]
        addi  r1, 1
        teste LU.RXF
        bz    se_nxt
        ld    r0, LU.RXD
        cmpi  r0, 0x05
        bnz   se_nxt
        ldi   r0, 1
        st    r0, LU.TXD
se_nxt: djnz  r4, se_lp
        jmp   start_busy

; --- 02h: Page Program (one-to-zero &=, 256-byte page wrap, configurable BUSY) ---
cmd_pp: tsti  r1, 2
        bz    wait_cs
        call  rx_addr
        bz    idle
        swap  r4, r4       ; page_base = A[15:8] << 8
        mov   r6, r2       ; page_off = A[7:0]
        ldi   r0, 0

pp_lp:  waite LU.RXF | LU.EV1, get
        tsti  r7, EV_RXF
        bz    pp_done
        mov   r2, r7
        ld    r3, LU.RXD
        ldi   r0, 1
        mov   r1, r4
        or    r1, r6
        shr   r1, r1
        call  mod_words
        ld    r7, [2]
        add   r1, r7
        ld    r7, [r1]
        tsti  r6, 1
        bnz   pp_odd
        swap  r3, r3
        li    r5, 0x00FF
        or    r3, r5
        jmp   pp_and
pp_odd: li    r5, 0xFF00
        or    r3, r5
pp_and: and   r7, r3
        st    r7, [r1]
        addi  r6, 1
        andi  r6, 0xFF
        tsti  r2, EV_CS_RISE
        bz    pp_lp

pp_done:
        cmpi  r0, 0
        bz    idle

start_busy:
        ld    r2, [10]     ; WR_COUNT++
        addi  r2, 1
        st    r2, [10]
        ldi   r1, 0
        ld    r2, [1]      ; BUSY_CLKS
        cmpi  r2, 0
        bz    st_done
        sync  r2
        ldi   r1, 1        ; BUSY=1, WEL=0
st_done:
        st    r1, [0]
        jmp   idle

wait_cs:
        ld    r2, LU.STAT
        tsti  r2, 0x20
        bnz   idle
        waite LU.RXF | LU.EV1, get
        tsti  r7, EV_CS_RISE
        bnz   idle
        ld    r2, LU.RXD   ; drain ignored byte so ERR2_OVERRUN stays clear
        jmp   wait_cs

; --- Subroutines ---
inc_w:  addi  r1, 1
        cmp   r1, r6
        bn    inc_ok
        ld    r1, [2]
inc_ok: ret

mod_words:
        ld    r7, [3]
mw_lp:  cmp   r1, r7
        bn    mw_ok
        sub   r1, r7
        jmp   mw_lp
mw_ok:  ret

rx_addr:
        mov   r0, r5
        call  rx_byte
        bz    rxa_ret
        call  rx_byte
        bz    rxa_ret
        mov   r4, r3
        call  rx_byte
        bz    rxa_ret
        mov   r2, r3
rxa_ret:
        jr    r0

rx_byte:
        waite LU.RXF | LU.EV1, get
        tsti  r7, EV_RXF
        bz    rxb_ret
        ld    r3, LU.RXD
rxb_ret:
        ret
