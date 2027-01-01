; W25Q-compatible SPI boot-flash target (modes 0 and 3).
; Commands: 9Fh (JEDEC ID), 05h (Status), 06h (WREN), 04h (WRDI),
;           03h (Read), 0Bh (Fast Read, 8 dummy clocks), 02h (Page Program), 20h (Sector Erase).
; Data page [0..31]:
;   [0] STATUS (bit0=BUSY, bit1=WEL)  [1] BUSY_CLKS  [2] IMG_BASE  [3] IMG_WORDS (pow2)
;   [4] IMG_END  [5] TXC_8  [6] TXC_16  [7] TXC_8_ARM  [8] TXC_16_ARM
;   [10] WR_COUNT  [11] LOG_IDX  [12] 0x4017  [13] IMG_MASK  [14] 0xFFFF  [15] 0xFF00
;   [16..31] 16-entry read-addr log
; Image packed big-endian (2 bytes/word) at [IMG_BASE .. IMG_END-1].

.pin SCK, ui3
.pin MOSI, ui4
.equ EV_RXF, 2
.equ EV_CS_RISE, 8
.equ TXC_XOR, 0            ; nonzero only for negative control

        ld    r0, [6]      ; apply TXC_XOR to TXC_16 (negative control only)
        ldi   r1, TXC_XOR
        xor   r0, r1
        st    r0, [6]

idle:   ld    r0, [7]      ; TXC_8_ARM: cut command byte at bit 6 for fast 05h/9Fh
        st    r0, LU.TXC
        ld    r0, LU.RXD   ; drain any stale RXD
idle_w: waite LU.RXF | LU.EV1, get
        tsti  r7, EV_RXF
        bz    idle_w       ; <7-bit truncated transfer: ignore EV1 and stay in idle
        ld    r0, LU.RXD   ; 7-bit prefix (cmd >> 1)

        cmpi  r0, 0x02     ; 04h (b0=0) or 05h (b0=1)?
        bz    pfx_04_05
        cmpi  r0, 0x4F     ; 9Fh (b0=1)?
        bz    pfx_9f
        cmpi  r0, 0x01     ; 02h (b0=0) or 03h (b0=1)?
        bnz   chk_nb
        tstp  MOSI, 1      ; t=43..46: inside [20..56] at 600 ns
        bnz   chk_nb       ; r0 stays 1 -> 03h Read
        ldi   r0, 0        ; r0 = 0 -> 02h Page Program

chk_nb: tsti  r7, EV_CS_RISE
        bnz   idle         ; 7-bit truncated command ended at bit 6
        ld    r1, [0]      ; update BUSY and reject non-05h commands while BUSY
        tsti  r1, 1
        bz    not_busy
        bndue wait_cs
        ldi   r1, 0
        st    r1, [0]
not_busy:
        cmpi  r0, 0x05     ; 0Bh Fast Read
        bz    cmd_fread
        cmpi  r0, 0x01     ; 03h Read
        bz    cmd_read
        cmpi  r0, 0x00     ; 02h Page Program
        bz    cmd_pp
        cmpi  r0, 0x10     ; 20h Sector Erase
        bz    cmd_se
        cmpi  r0, 0x03     ; 06h WREN
        bnz   wait_cs
        ldi   r1, 2
set_st: st    r1, [0]
        jmp   wait_cs

; --- 04h (WRDI) / 05h (Read Status Register-1) ---
pfx_04_05:
        ld    r1, [0]
        tsti  r1, 1        ; update BUSY before first TX byte (t<=50 <= 54 at 600 ns)
        bz    p05_first
        bndue p05_first
        ldi   r1, 0
p05_first:
        st    r1, LU.TXD   ; flushed by restart if command is 04h
        tstp  MOSI, 1      ; t=43..54: inside [20..56] at 600 ns
        bz    cmd_wrdi
rdsr_w: waite LU.TXE | LU.EV1, get
        tsti  r7, EV_CS_RISE
        bnz   rdsr_end
        tsti  r1, 1        ; re-check BUSY deadline while CS stays low
        bz    rdsr_tx
        bndue rdsr_tx
        ldi   r1, 0
rdsr_tx:
        st    r1, LU.TXD
        jmp   rdsr_w
rdsr_end:
        st    r1, [0]      ; persist cleared BUSY=0 on exit
        jmp   idle

; --- 9Fh: JEDEC ID (EF 40 17) ---
pfx_9f: ld    r1, [0]
        tsti  r1, 1
        bz    rdid_go
        bndue wait_cs
rdid_go:
        ldi   r3, 0xEF     ; TXC is already TXC_8_ARM -> shifts 0xEF right after bit 7
        st    r3, LU.TXD
        ld    r2, [6]      ; TXC_16 (tag[2]=0) for 0x4017
        st    r2, LU.TXC
        ld    r3, [12]     ; 0x4017
        st    r3, LU.TXD
        jmp   wait_cs

; --- 04h: Write Disable ---
cmd_wrdi:
        tsti  r1, 1
        bnz   wait_cs
        ldi   r1, 0
        jmp   set_st

; --- 03h: Read Data (1-bit-early address on byte 3, O(1) power-of-two mask) ---
cmd_read:
        call  rx_byte      ; A23..16
        bz    idle
        ld    r2, [5]      ; TXC_8 (tag[2]=0): reset done7
        st    r2, LU.TXC
        call  rx_byte      ; A15..8
        bz    idle
        mov   r4, r3
        ld    r2, [8]      ; TXC_16_ARM: arm tag[2]=1 for byte 3
        st    r2, LU.TXC
        swap  r0, r4
        shr   r0, r0       ; A[15:8] << 7 (word offset)
        ld    r5, [13]     ; IMG_MASK
        and   r0, r5
        ld    r6, [2]      ; IMG_BASE (preloaded before critical path)
        ld    r2, [7]      ; TXC_8_ARM (preloaded before critical path)

        ; Critical path from bit 6 of byte 3 (even: 43..46 clks, odd: 47..50 clks <= 54):
        waite LU.RXF | LU.EV1, get
        ld    r1, LU.RXD   ; A[7:1] (0..127)
        add   r1, r0
        and   r1, r5       ; O(1) wrap for any power-of-two image size
        add   r1, r6
        ld    r3, [r1]     ; {mem[2k], mem[2k+1]}
wf_03:  tstp  SCK, 1       ; t=27..30: inside [20..38] at 600 ns, waits at 50 kHz
        bnz   wf_03
        tstp  MOSI, 1
        bnz   rd03_odd
        st    r3, LU.TXD
        ldi   r0, 0
        jmp   rd03_fin
rd03_odd:
        st    r2, LU.TXC   ; TXC_8_ARM: push odd byte immediately
        st    r3, LU.TXD
        ldi   r0, 1
rd03_fin:
        tsti  r7, EV_CS_RISE
        bnz   idle         ; truncated at bit 6 -> restart already flushed TXD
        ld    r2, LU.RXD
        shl   r2, r2
        or    r2, r0
        jmp   rd_start

; --- 0Bh: Fast Read (8 dummy clocks, O(1) wrap, 16-bit streaming up to 5.56 MHz) ---
cmd_fread:
        call  rx_addr
        bz    idle
        mov   r2, r3
        swap  r1, r4
        or    r1, r2
        shr   r1, r1       ; word offset
        ld    r5, [13]     ; IMG_MASK
        and   r1, r5       ; O(1) wrap for any 24-bit address
        ld    r0, [2]      ; IMG_BASE
        add   r1, r0
        ld    r3, [r1]
        ld    r0, [8]      ; TXC_16_ARM: arm tag[2]=1 for dummy byte
        tsti  r2, 1
        bz    rd_tx_go
        ld    r0, [7]      ; TXC_8_ARM: odd start byte
rd_tx_go:
        st    r0, LU.TXC
        st    r3, LU.TXD

; Shared read streaming: pre-load word 1 with TXC_16 (tag[2]=0), log addr, stream 16-bit
rd_start:
        ld    r6, [4]      ; IMG_END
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
        own   r0, r0
        st    r4, [r0+16]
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

; --- 20h: Sector Erase (erases RAM image when A23..12 == 0, answers 05h BUSY=1) ---
cmd_se: tsti  r1, 2
        bz    wait_cs
        call  rx_addr      ; r6 = A23..16, r4 = A15..8, r3 = A7..0
        bz    idle
        waite LU.EV1
        andi  r4, 0xF0     ; sector 0 requires A23..16 == 0 and A15..12 == 0
        or    r6, r4
        bnz   start_busy
        ld    r1, [7]      ; TXC_8_ARM: respond 0x01 to 05h polls during erase
        st    r1, LU.TXC
        ld    r1, [2]      ; IMG_BASE
        ld    r4, [3]      ; IMG_WORDS
        ld    r3, [14]     ; 0xFFFF
se_lp:  st    r3, [r1]
        addi  r1, 1
        teste LU.RXF
        bz    se_nxt
        ld    r0, LU.RXD
        cmpi  r0, 0x02     ; 05h 7-bit prefix
        bnz   se_nxt
        ldi   r0, 1
        st    r0, LU.TXD
se_nxt: djnz  r4, se_lp
        jmp   start_busy

; --- 02h: Page Program (one-to-zero &=, 256-byte page wrap, O(1) mask) ---
cmd_pp: tsti  r1, 2
        bz    wait_cs
        call  rx_addr      ; r4 = A15..8, r3 = A7..0
        bz    idle
        swap  r4, r4
        shr   r4, r4       ; page word base = A[15:8] << 7
        mov   r6, r3       ; page_off = A[7:0]
        ld    r5, [13]     ; IMG_MASK
        waite LU.RXF | LU.EV1, get
        tsti  r7, EV_RXF
        bz    idle         ; 0 data bytes -> do not program or set BUSY
        jmp   pp_body

pp_lp:  waite LU.RXF | LU.EV1, get
        tsti  r7, EV_RXF
        bz    start_busy
pp_body:
        mov   r2, r7
        ld    r3, LU.RXD
        shr   r1, r6
        add   r1, r4
        and   r1, r5
        ld    r7, [2]      ; IMG_BASE
        add   r1, r7
        ld    r7, [r1]
        tsti  r6, 1
        bnz   pp_odd
        swap  r3, r3
        ldi   r0, 0xFF
pp_and: or    r3, r0
        and   r7, r3
        st    r7, [r1]
        addi  r6, 1
        andi  r6, 0xFF
        tsti  r2, EV_CS_RISE
        bz    pp_lp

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
        waite LU.RXF | LU.EV1, get
        tsti  r7, EV_CS_RISE
        bnz   idle
        ld    r2, LU.RXD   ; drain ignored byte so ERR2_OVERRUN stays clear
        jmp   wait_cs

pp_odd: ld    r0, [15]     ; 0xFF00
        jmp   pp_and

; --- Subroutines ---
inc_w:  addi  r1, 1
        cmp   r1, r6
        bn    inc_ok
        ld    r1, [2]
inc_ok: ret

rx_addr:
        mov   r0, r5
        call  rx_byte
        bz    rxa_ret
        mov   r6, r3
        ld    r2, [5]      ; TXC_8 (tag[2]=0)
        st    r2, LU.TXC
        call  rx_byte
        bz    rxa_ret
        mov   r4, r3
        call  rx_byte
rxa_ret:
        jr    r0

rx_byte:
        waite LU.RXF | LU.EV1, get
        tsti  r7, EV_RXF
        bz    rxb_ret
        ld    r3, LU.RXD
rxb_ret:
        ret
