; SPI boot flash like a W25Q, modes 0 and 3. Line unit: see spi_flash.v.
; Commands: 9Fh identification, 05h status, 06h and 04h write enable, 03h read, 0Bh fast read, 02h program, 20h erase.
;
; A word of the image is two bytes with their bits interleaved, the even address first. To one address bit before the end,
; the thread queues the word, and the line unit picks the byte with the last bit. So there is no time to lose at `idle`
; (05h, 9Fh) and at `read0` (03h). The rest is as short as it is to be back at `idle` soon after the select rises.
;
; Address words: A23 to one above the size of the image, and then the offset in the image, which needs no sum.
; All the received words have eight bits or more. So a transfer that is cut leaves nothing to restore for the next command.
;
; Page: +0..62 answers and variables, then the image. An opcode with its bits 7, 6, 4 and 2 in `ANSWERS` has its first answer
; at that address, 0 if it has none. The variables are at the other ones.

.pin CS, ui5

.equ ANSWERS, 0b110101
.equ STATUS, 1
.equ BUSY, 1                ; bits of STATUS, in the lane of the odd byte
.equ ENABLED, 4
.equ HEAD, 2                ; CTRL for words of different sizes: A23 to above the offset,
.equ OFFSET, 3              ; the offset without A0,
.equ OFFSET_A0, 6           ; and with it
.equ ARM, 7                 ; TXC with the tags of spi_flash.v
.equ OFF, 8
.equ SPREAD, 9
.equ FIRST, 10              ; address of the image,
.equ LAST, 11               ; of its last word,
.equ MASK, 12               ; its words minus one
.equ LOG, 13                ; a ring of 16 heads of an address, one of offsets, and one of A0
.equ READS, 14
.equ WRITES, 15
.equ BUSY_CLOCKS, 18
.equ LEFT, 19               ; words still to erase
.equ ID1, 22
.equ ID2, 23
.equ ODD_LANE, 24           ; 0x5555
.equ BEFORE, 25             ; the address before the image
.equ NOT_SECTOR0, 26        ; bits of the head that are 0 in the first 4 KB
.equ PAGE, 27               ; bits of the offset without A0 that stay in a program,
.equ IN_PAGE, 28            ; and of the offset that count
.equ WIDE, 29               ; CTRL for words of 16 bits
.equ SIZE, 30               ; words of the image

.equ IMAGE, 63              ; the image in thread 0
.equ FAST, 1                ; 0: the image is not in thread 0, or is so small that the offset has bits above it

.equ EV_RXF, 2
.equ EV_SIX, 4              ; LU.EV0: six bits of a byte are in
.equ EV_SELECT, 8           ; LU.EV1: the select rose
        jmp   restore

; Program and erase. r4: opcode. r6: the last bits of the address, with A0.
write:  ld    r0, [WIDE]            ; the line unit cuts this word after A0, and the words of the data have 16 bits
        jal   r5, head_wait
        ld    r0, [SPREAD]
        st    r0, LU.TXD            ; as in `read`
        st    r0, LU.TXC
        teste LU.EV1
        bnz   restore
        ldi   r5, BUSY
        ld    r0, [NOT_SECTOR0]
        and   r0, r2
        ldi   r1, 0                 ; words to erase: all, if the address is in the first 4 KB
        bnz   write_offset
        ld    r1, [SIZE]
write_offset:
        waite LU.RXF | LU.EV1, get
        ld    r6, LU.RXD
        tsti  r7, EV_RXF
        bz    restore
        cmpi  r4, 0x20
        bz    erase

; Program: bits only go from 1 to 0. A received word has ones at the bits of the other byte.
; r2: address of the page. r6: place in it, in bytes. r4: mask of that place. r1: address of the word r3.
        tsti  r7, EV_SELECT
        bnz   restore
        ld    r4, [IN_PAGE]
        ld    r2, [PAGE]
        shr   r0, r6
        teste LU.EV1
        bnz   restore
        and   r2, r0
        ld    r0, [FIRST]
        add   r2, r0
        and   r6, r4
        shr   r1, r6
        add   r1, r2
        ld    r3, [r1]
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        tsti  r7, EV_RXF
        bz    restore               ; without data nothing happens
        cmpi  r7, EV_RXF
        bz    program_lane
        jmp   program_last
program_byte:
        addi  r6, 1
        and   r6, r4
        shr   r1, r6
        add   r1, r2
        ld    r3, [r1]
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        cmpi  r7, EV_RXF
        bnz   program_last
program_lane:
        teste LU.EV0                ; of this byte. Later it may be the one of the first 05h
        tsti  r6, 1
        bnz   program_word
        shl   r0, r0
        addi  r0, 1
program_word:
        and   r3, r0
        st    r3, [r1]
        teste LU.EV1
        bz    program_byte
        jmp   start_busy

; The select rose: alone, or right after a byte.
program_last:
        teste LU.EV0
        tsti  r7, EV_RXF
        bz    start_busy
        tsti  r6, 1
        bnz   last_word
        shl   r0, r0
        addi  r0, 1
last_word:
        and   r3, r0
        st    r3, [r1]

; r5: BUSY. The first 05h may be on its way: first its answer, and then the rest.
start_busy:
        ld    r0, [ARM]
        st    r0, LU.TXC
        tstp  CS, 0
        bz    started
        waite LU.EV0 | LU.EV1, get
        st    r5, LU.TXD
started:
        st    r5, [STATUS]
        ldi   r3, BUSY              ; `ldi` leaves the flag of `tstp`
        ld    r0, [BUSY_CLOCKS]
        sync  r0
        bz    busy_next
        jmp   busy_answered

; Busy. Only 05h has an answer. While the select is high, the erase goes on. r3: status.
busy_status:
        ld    r3, [STATUS]
busy_next:
        tstp  CS, 0
        bnz   busy_selected
        jal   r6, work
        ld    r3, [STATUS]
        tsti  r3, BUSY
        bnz   busy_next
        jmp   idle
busy:   teste LU.RXF | LU.EV0 | LU.EV1
        ld    r0, LU.RXD
        jmp   busy_status
busy_selected:
        waite LU.EV0 | LU.EV1, get
        st    r3, LU.TXD
busy_answered:
        cmpi  r7, EV_SIX
        bnz   busy
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        tsti  r7, EV_RXF
        bz    busy
        cmpi  r0, 0x05
        bz    status
busy_ignore:
        tsti  r7, EV_SELECT
        bnz   busy
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        jmp   busy_ignore

; Erases one word, or ends the busy time when it is over.
work:   ld    r1, [LEFT]
        or    r1, r1
        bz    work_time
        ld    r0, [BEFORE]
        add   r0, r1
        ldi   r7, 0
        not   r7, r7
        st    r7, [r0]
        addi  r1, -1
        st    r1, [LEFT]
        bnz   worked
        ld    r0, [BUSY_CLOCKS]
        sync  r0
        jr    r6
work_time:
        bndue worked
        st    r1, [STATUS]          ; r1 is 0
        ld    r0, [WRITES]
        addi  r0, 1
        st    r0, [WRITES]
worked: jr    r6

; Erase. With one byte more it does nothing.
erase:  teste LU.EV0
        tsti  r7, EV_SELECT
        bnz   erase_start
        waite LU.RXF | LU.EV1, get
        cmpi  r7, EV_SELECT
        bnz   refused
erase_start:
        st    r1, [LEFT]
        jmp   start_busy

; The select rose. Old flags go, also those of a short select that came and went meanwhile.
; To be back at `idle` there is the time until the sixth bit of the next command. So nothing here is long without a look
; at the select.
restore:
        ld    r0, [ARM]
        st    r0, LU.TXC
end:    teste LU.RXF | LU.EV0 | LU.EV1
        ld    r0, LU.RXD

idle:   waite LU.EV0 | LU.EV1, get
        ld    r1, LU.RXS
        andi  r1, ANSWERS
        bz    address
        own   r1, r1                ; not in thread 0, where 9Fh needs its time at the highest rate
        ld    r3, [r1]
        st    r3, LU.TXD

; Commands without address.
answered:
        cmpi  r7, EV_SIX
        bnz   end
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        tsti  r7, EV_RXF
        bz    end
        cmpi  r0, 0x06              ; first: the next command may come at once
        bz    enable
        cmpi  r0, 0x04
        bz    disable
        tsti  r7, EV_SELECT
        bnz   end
        teste LU.EV1
        bnz   end
        cmpi  r0, 0x05
        bz    status
        cmpi  r0, 0x9F
        bz    identify
        jmp   ignoring
disable:
        ldi   r0, 0
        jmp   change_enable
enable: ldi   r0, ENABLED
change_enable:                      ; with one byte more it does nothing
        tsti  r7, EV_SELECT
        bnz   set_status
        waite LU.RXF | LU.EV0 | LU.EV1, get
        cmpi  r7, EV_SELECT
        bnz   ignored
set_status:
        st    r0, [STATUS]
        teste LU.EV1                ; of a short select after this one. The other flags are down, and 02h may be on its way
        jmp   idle
ignoring:
        waite LU.RXF | LU.EV0 | LU.EV1, get
ignored:
        ld    r0, LU.RXD
        tsti  r7, EV_SELECT
        bz    ignoring
        jmp   idle

identify:
        ld    r3, [ID1]
        st    r3, LU.TXD
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        cmpi  r7, EV_RXF
        bnz   end
        ld    r3, [ID2]
        st    r3, LU.TXD
        jmp   ignoring

; The status, r3, for as long as the select is low. Between two bytes there is time to erase a word.
status_byte:
        ld    r3, [STATUS]
        st    r3, LU.TXD
        tsti  r3, BUSY
        bz    status_wait
        teste LU.EV1
        bnz   busy
        jal   r6, work
status_wait:
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
status: tsti  r7, EV_SELECT
        bz    status_byte
        tsti  r3, BUSY
        bnz   busy
        teste LU.EV0 | LU.EV1
        jmp   idle

; Commands with address. The line unit takes the size of a word with its first bit.
address:
        ld    r5, [HEAD]
        st    r5, LU.CTRL
        cmpi  r7, EV_SIX
        bnz   end
        waite LU.RXF | LU.EV1, get
        ld    r4, LU.RXD
        cmpi  r7, EV_RXF
        bnz   end
        cmpi  r4, 0x03
        bz    read
        cmpi  r4, 0x0B
        bz    fast
        ld    r1, [OFF]             ; here, because `head` would come too late
        st    r1, LU.TXC
        ld    r3, [STATUS]
        teste LU.EV1
        bnz   restore
        tsti  r3, ENABLED
        bz    refused
        cmpi  r4, 0x02
        bz    write
        cmpi  r4, 0x20
        bz    write
refused:
        ld    r0, [ARM]
        st    r0, LU.TXC
        teste LU.EV0
        jmp   ignored

; r0: size of the word after the head. Returns the head in r2, with the line unit disarmed.
head:   ld    r1, [OFF]
head_wait:
        waite LU.EV0 | LU.EV1, get
        cmpi  r7, EV_SIX
        bnz   restore
        st    r1, LU.TXC            ; before the end of this byte, which would cut the head
        st    r0, LU.CTRL
        waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD
        cmpi  r7, EV_RXF
        bnz   restore
        teste LU.EV0
        jr    r5

; The head goes to the log, at r5. r6: where to go back. The log counts the read later, when the rest of the address is there.
log_head:
        ld    r5, [READS]
        andi  r5, 15
        ld    r0, [LOG]
        add   r5, r0
        teste LU.EV1
        bnz   restore
        st    r2, [r5]
        ld    r4, [ODD_LANE]
        ld    r2, [FIRST]
        jr    r6

; The tag has to change after A8, which may not have come yet. What is sent here keeps the old tag, and it goes away in the
; first bits of the last address byte: then the new one counts.
read:   ld    r0, [OFFSET]
        jal   r5, head
        ld    r0, [ARM]
        st    r0, LU.TXD
        st    r0, LU.TXC
        teste LU.EV1
        bnz   end
        jal   r6, log_head
        jmp   readN + FAST * (read0 - readN)
readN:  ld    r0, [MASK]
        waite LU.RXF | LU.EV1, get
        ld    r1, LU.RXD
        and   r0, r1
        add   r0, r2
        ld    r3, [r0]
        st    r3, LU.TXD
        cmpi  r7, EV_RXF
        bnz   end
        st    r1, [r5+16]
        mov   r1, r0
        jmp   stream
read0:  waite LU.RXF | LU.EV1, get
        ld    r1, LU.RXD            ; the address without A0
        ld    r3, [r1+IMAGE]
        st    r3, LU.TXD
        cmpi  r7, EV_RXF
        bnz   end
        st    r1, [r5+16]
        add   r1, r2

; r1: address of the word r3, whose even or odd byte is the first one. r4: 0x5555. r5: place in the log.
; All the other bytes go in both lanes, so it does not matter here which one the line unit took.
stream: waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD            ; A0
        cmpi  r7, EV_RXF
        bnz   end
second: or    r2, r2
        bz    second_odd
        addi  r1, 1
        ld    r0, [LAST]
        cmp   r0, r1
        bnn   second_even
        ld    r1, [FIRST]
second_even:
        ld    r3, [r1]
        teste LU.EV1
        bnz   end
        shr   r0, r3
second_send:
        and   r0, r4
        shl   r7, r0
        or    r0, r7
        st    r0, LU.TXD
        st    r2, [r5+32]
        ld    r7, [READS]
        addi  r7, 1
        st    r7, [READS]
        teste LU.EV1
        bnz   end
        djnz  r2, next              ; r2 was 0

odd:    mov   r0, r3
        and   r0, r4
        shl   r7, r0
        or    r0, r7
        waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD
        cmpi  r7, EV_RXF
        bnz   end
        st    r0, LU.TXD
next:   addi  r1, 1
        ld    r0, [LAST]
        cmp   r0, r1
        bnn   even
        ld    r1, [FIRST]
even:   ld    r3, [r1]
        teste LU.EV1                ; half way between two bytes
        bnz   end
        shr   r0, r3
        and   r0, r4
        shl   r7, r0
        or    r0, r7
        waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD
        cmpi  r7, EV_RXF
        bnz   end
        st    r0, LU.TXD
        teste LU.EV1
        bnz   end
        jmp   odd
second_odd:                         ; here, because the other way has more to do
        teste LU.EV1
        bnz   end
        mov   r0, r3
        jmp   second_send

; The first byte also goes in both lanes: the last bit before it says nothing. It waits until there are six bits of the dummy
; byte, because the line unit throws away what comes before.
fast:   ld    r0, [OFFSET_A0]
        jal   r5, head
        jal   r6, log_head
        mov   r3, r2
        ld    r6, [MASK]
        waite LU.EV0 | LU.EV1, get  ; the one of the address
        cmpi  r7, EV_SIX
        bnz   restore
        ld    r0, [ARM]
        waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD
        cmpi  r7, EV_RXF
        bnz   restore
        st    r0, LU.TXC
        shr   r1, r2
        st    r1, [r5+16]
        and   r1, r6
        teste LU.EV1
        bnz   end
        add   r1, r3
        ld    r3, [r1]
        mov   r0, r3
        andi  r2, 1
        bnz   fast_send
        shr   r0, r3
fast_send:
        and   r0, r4
        shl   r7, r0
        or    r0, r7
        waite LU.EV0 | LU.EV1, get
        st    r0, LU.TXD
        cmpi  r7, EV_SIX
        bnz   end
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        cmpi  r7, EV_RXF
        bz    second
        jmp   end
