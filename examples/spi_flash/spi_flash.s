; SPI boot flash like a W25Q, modes 0 and 3. Line unit: see spi_flash.v.
; Commands: 9Fh identification, 05h status, 06h and 04h write enable, 03h read, 0Bh fast read, 02h program, 20h erase.
;
; A word of the image is two bytes with their bits interleaved, the even address first. To one address bit before the end,
; the thread queues the word, and the line unit picks the byte with the last bit. So there is no time to lose at `idle`
; (05h, 9Fh) and at `read0` (03h).
;
; Everywhere else the clock that counts is the one of the NEXT command. It may start 50 ns after the select rises, and `idle`
; has to read its first six bits before there are seven. From the rise to that read there are 16 instructions in the worst turn.
; So no path goes longer than that without a look at the select, its own way back to `idle` included. And EV0, six bits, may
; already be the one of the next command: only who has an old one clears it, which is who was in an address (`cut`).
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
.equ ONES, 19               ; 0xFFFF, an erased word
.equ ID1, 22
.equ ID2, 23
.equ ODD_LANE, 24           ; 0x5555
.equ NOT_SECTOR0, 26        ; bits of the head that are 0 in the first 4 KB
.equ PAGE, 27               ; bits of the offset without A0 that stay in a program,
.equ IN_PAGE, 28            ; and of the offset that count
.equ WIDE, 29               ; CTRL for words of 16 bits
.equ SIZE, 30               ; words of the image

.equ IMAGE, 63              ; the image in thread 0
.equ FAST, 1                ; 0: the image is not in thread 0, or is so small that the offset has bits above it

.equ EV_RXF, 2
.equ EV_SIX, 4              ; LU.EV0: six bits of a byte are in, outside the data
.equ EV_SELECT, 8           ; LU.EV1: the select rose
        ld    r0, LU.RXD        ; drop any unread word and clear LU.RXF on start
        jmp   restore

; Program and erase. r4: opcode. r0: WIDE. The line unit cuts the word of the offset after A0, and the words of the data have
; 16 bits.
write:  jal   r3, head_wait
        ld    r0, [SPREAD]
        ldi   r5, BUSY
        teste LU.EV1
        bnz   restore
        st    r0, LU.TXD            ; as in `read`
        st    r0, LU.TXC
        waite LU.RXF | LU.EV1, get
        ld    r6, LU.RXD
        cmpi  r7, EV_RXF
        bnz   write_end
        teste LU.EV0                ; the last one of this command
        cmpi  r4, 0x20
        bz    erase

; Program: bits only go from 1 to 0. A received word has ones at the bits of the other byte.
; r2: address of the page. r6: place in it, in bytes. r4: mask of that place. r1: address of the word r3.
        teste LU.EV1
        bnz   restore
        ld    r4, [IN_PAGE]
        ld    r2, [PAGE]
        shr   r0, r6
        and   r2, r0
        ld    r0, [FIRST]
        add   r2, r0
        teste LU.EV1
        bnz   restore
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
        tsti  r6, 1
        bnz   program_word
        shl   r0, r0
        addi  r0, 1
program_word:
        and   r3, r0
        st    r3, [r1]
        teste LU.EV1
        bz    program_byte
        jmp   programmed

; The select rose: alone, or right after a byte.
program_last:
        tsti  r7, EV_RXF
        bz    programmed
        tsti  r6, 1
        bnz   last_word
        shl   r0, r0
        addi  r0, 1
last_word:
        and   r3, r0
        st    r3, [r1]
programmed:
        ld    r2, [ONES]            ; nothing to erase

; r5: BUSY. r2: head of the address of an erase. The first 05h may be on its way: first its answer, and then the rest.
start_busy:
        ld    r0, [ARM]
        st    r0, LU.TXC
        tstp  CS, 0
        bz    started
        waite LU.EV0 | LU.EV1, get
        st    r5, LU.TXD
started:
        st    r5, [STATUS]
        ldi   r1, 0                 ; words to erase: all, if the address is in the first 4 KB
        ld    r0, [NOT_SECTOR0]
        and   r0, r2
        bnz   erase_none
        ld    r1, [SIZE]
erase_none:
        ld    r4, [LAST]            ; the first one, and what goes there
        ld    r2, [ONES]
        ld    r0, [BUSY_CLOCKS]
        sync  r0
        jmp   busy_answered         ; r7 is EV_SIX only after the `waite`

; Busy. Only 05h has an answer. The erase goes on while the select is high, and one word in each byte of 05h.
busy_end:
        ld    r0, LU.RXD            ; the last byte came right before the select rose
busy:   teste LU.EV1
busy_next:
        tstp  CS, 0
        bnz   busy_selected
        or    r1, r1
        bz    busy_high
        st    r2, [r4]
        addi  r4, -1
        djnz  r1, busy_next
        ld    r0, [BUSY_CLOCKS]
        sync  r0
        jmp   busy_next
busy_high:
        bndue busy_next
        st    r1, [STATUS]          ; r1 is 0
        ld    r0, [WRITES]
        addi  r0, 1
        st    r0, [WRITES]
        jmp   again
busy_selected:
        waite LU.EV0 | LU.EV1, get
        st    r5, LU.TXD
busy_answered:
        cmpi  r7, EV_SIX
        bnz   busy
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        cmpi  r7, EV_RXF
        bnz   busy
        cmpi  r0, 0x05
        bz    busy_byte
busy_ignore:
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        tsti  r7, EV_SELECT
        bz    busy_ignore
        jmp   busy
busy_byte:
        st    r5, LU.TXD
        teste LU.EV1
        bnz   busy_end
        or    r1, r1
        bz    busy_low
        st    r2, [r4]
        addi  r4, -1
        djnz  r1, busy_wait
        ld    r0, [BUSY_CLOCKS]
        sync  r0
busy_wait:
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        tsti  r7, EV_SELECT
        bz    busy_byte
        jmp   busy
busy_low:
        bndue busy_wait
        teste LU.EV1                ; then the next time
        bnz   busy_end
        st    r1, [STATUS]
        ld    r0, [WRITES]
        addi  r0, 1
        st    r0, [WRITES]
        mov   r3, r1
        jmp   status_wait

; The select rose right after the address of a write, or before.
write_end:
        tsti  r7, EV_RXF
        bz    restore
        cmpi  r4, 0x20
        bnz   restore
        teste LU.EV0
        jmp   start_busy

; Erase. With one byte more it does nothing.
erase:  waite LU.RXF | LU.EV1, get
        cmpi  r7, EV_SELECT
        bz    start_busy
        ld    r0, LU.RXD
        tsti  r7, EV_SELECT
        bnz   restore
refused:
        ld    r0, [ARM]
        st    r0, LU.TXC
refused_wait:
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        tsti  r7, EV_SELECT
        bz    refused_wait
        jmp   cut

; Commands without address, from `idle`. r0: opcode - 2
answered:
        teste LU.EV1
        bnz   again
        cmpi  r0, 0x05 - 2
        bz    status
        cmpi  r0, 0x9F - 2
        bnz   ignoring
        ld    r3, [ID1]
        st    r3, LU.TXD
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        cmpi  r7, EV_RXF
        bnz   again
        ld    r3, [ID2]
        st    r3, LU.TXD
ignoring:
        waite LU.RXF | LU.EV1, get
ignored:
        ld    r0, LU.RXD
        tsti  r7, EV_SELECT
        bnz   again
        jmp   ignoring

; The status, r3, for as long as the select is low. Nobody changes it meanwhile.
status: st    r3, LU.TXD
status_wait:
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        tsti  r7, EV_SELECT
        bz    status
        jmp   again

; Back from an address: the line unit is armed for an opcode again, and the old EV0 goes.
restore:
        ld    r0, [ARM]
        st    r0, LU.TXC
cut:    teste LU.EV0 | LU.EV1
        jmp   idle

end:    ld    r0, LU.RXD
        jmp   again

; The select rose right after an opcode. Only 06h and 04h do something with one byte. r0: what the status will be
answered_end:
        addi  r0, -2
        tsti  r0, 0xF9
        bnz   again
set_status:
        st    r0, [STATUS]

; The select rose. `teste` takes away a short select that came and went meanwhile.
again:  teste LU.EV1

idle:   waite LU.EV0 | LU.EV1, get
        ld    r1, LU.RXS
        andi  r1, ANSWERS
        bz    address
        own   r1, r1                ; not in thread 0, where 9Fh needs its time at the highest rate
        ld    r3, [r1]
        st    r3, LU.TXD

; Commands without address. The first byte puts the line unit in the data, so there is no EV0 until the select rises.
        cmpi  r7, EV_SIX
        bnz   again
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        tsti  r7, EV_RXF
        bz    again
        tsti  r7, EV_SELECT
        bnz   answered_end
        addi  r0, -2                ; 04h and 06h first: the next command may come at once. 2 or ENABLED: only the odd
        tsti  r0, 0xF9              ; bits go to the wire. And 02h and 08h are not here
        bnz   answered
        waite LU.RXF | LU.EV1, get
        cmpi  r7, EV_SELECT
        bz    set_status
        jmp   ignored               ; with one byte more it does nothing
; Commands with address. The line unit takes the size of a word with its first bit.
address:
        ld    r5, [HEAD]
        st    r5, LU.CTRL
        cmpi  r7, EV_SIX
        bnz   again
        waite LU.RXF | LU.EV1, get
        ld    r4, LU.RXD
        cmpi  r7, EV_RXF
        bnz   again
        teste LU.EV1
        bnz   again
        ld    r1, [OFF]             ; before the end of this byte, which would cut the head. It also lets EV0 come
        st    r1, LU.TXC
        cmpi  r4, 0x03
        bz    read
        cmpi  r4, 0x0B
        bz    fast
        ld    r3, [STATUS]
        teste LU.EV1
        bnz   restore
        tsti  r3, ENABLED
        bz    refused
        ld    r0, [WIDE]
        teste LU.EV1
        bnz   restore
        cmpi  r4, 0x02
        bz    write
        cmpi  r4, 0x20
        bz    write
        jmp   refused

; r0: size of the word after the head. Returns to r3 with the head in r2, and for the reads r5: place
; in the log, r4: 0x5555, r1: MASK, r6: LAST. All of it here, because this byte and the next one leave time.
head:   ld    r5, [READS]
        andi  r5, 15
        ld    r1, [LOG]
        add   r5, r1
        teste LU.EV1
        bnz   restore
        ld    r4, [ODD_LANE]
        ld    r1, [MASK]
        ld    r6, [LAST]
head_wait:
        waite LU.EV0 | LU.EV1, get
        cmpi  r7, EV_SIX
        bnz   restore
        st    r0, LU.CTRL
        waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD
        cmpi  r7, EV_RXF
        bnz   restore
        teste LU.EV0
        jr    r3

; The tag has to change after A8, which may not have come yet. What is sent here keeps the old tag, and it goes away in the
; first bits of the last address byte: then the new one counts.
; The log counts the read later, when the rest of the address is there.
read:   teste LU.EV1
        bnz   restore
        ld    r0, [OFFSET]
        jal   r3, head
        ld    r0, [ARM]
        st    r0, LU.TXD
        st    r0, LU.TXC
        teste LU.EV1
        bnz   cut
        st    r2, [r5]
        ld    r2, [FIRST]
        jmp   readN + FAST * (read0 - readN)
readN:  waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        and   r1, r0
        add   r1, r2
        ld    r3, [r1]
        st    r3, LU.TXD
        cmpi  r7, EV_RXF
        bnz   cut
        teste LU.EV0                ; the last one of this command
        waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD            ; A0
        cmpi  r7, EV_RXF
        bnz   again
        st    r0, [r5+16]
        jmp   read_second
read0:  waite LU.RXF | LU.EV1, get
        ld    r1, LU.RXD            ; the address without A0
        ld    r3, [r1+IMAGE]
        st    r3, LU.TXD
        cmpi  r7, EV_RXF
        bnz   cut
        teste LU.EV0
        st    r1, [r5+16]
        add   r1, r2
        waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD            ; A0
        cmpi  r7, EV_RXF
        bnz   again

; The second byte of 03h. r1: address of the word r3, whose even or odd byte is the first one. The line unit stays in the lane
; of the first byte, so one shift puts this one there. What the other lane has does not matter.
read_second:
        or    r2, r2
        bz    read_odd
        addi  r1, 1
        ld    r7, [READS]
        addi  r7, 1
        teste LU.EV1
        bnz   again
        cmp   r6, r1
        bnn   read_even
        ld    r1, [FIRST]
read_even:
        ld    r3, [r1]
        shr   r0, r3
        st    r0, LU.TXD
        st    r2, [r5+32]
        st    r7, [READS]
        teste LU.EV1
        bnz   end
        jmp   odd
read_odd:
        ld    r7, [READS]
        teste LU.EV1
        bnz   again
        shl   r0, r3
        st    r0, LU.TXD
        st    r2, [r5+32]
        addi  r7, 1
        st    r7, [READS]
        teste LU.EV1
        bnz   end
        jmp   next

; r1: address of the word r3. r4: 0x5555. r6: the last address. From here on all the bytes go in both lanes.
odd:    mov   r0, r3
        and   r0, r4
        shl   r7, r0
        or    r0, r7
        waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD
        cmpi  r7, EV_RXF
        bnz   again
        st    r0, LU.TXD
next:   addi  r1, 1
        cmp   r6, r1
        bnn   even
        ld    r1, [FIRST]
even:   teste LU.EV1                ; half way between two bytes
        bnz   end
        ld    r3, [r1]
        shr   r0, r3
        and   r0, r4
        shl   r7, r0
        or    r0, r7
        waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD
        cmpi  r7, EV_RXF
        bnz   again
        st    r0, LU.TXD
        teste LU.EV1
        bnz   end
        jmp   odd

; The first byte also goes in both lanes: the last bit before it says nothing. It waits until there are six bits of the dummy
; byte, because the line unit throws away what comes before.
fast:   teste LU.EV1
        bnz   restore
        ld    r0, [OFFSET_A0]
        jal   r3, head
        teste LU.EV1
        bnz   restore
        st    r2, [r5]
        ld    r3, [FIRST]
        waite LU.EV0 | LU.EV1, get  ; the one of the address
        cmpi  r7, EV_SIX
        bnz   restore
        ld    r0, [ARM]
        waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD
        cmpi  r7, EV_RXF
        bnz   restore
        st    r0, LU.TXC
        shr   r0, r2
        st    r0, [r5+16]
        and   r1, r0
        add   r1, r3
        ld    r3, [r1]
        teste LU.EV1
        bnz   cut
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
        bnz   again
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        cmpi  r7, EV_RXF
        bnz   again

; The second byte of 0Bh
        or    r2, r2
        bz    fast_odd
        addi  r1, 1
        cmp   r6, r1
        bnn   fast_even
        ld    r1, [FIRST]
fast_even:
        ld    r3, [r1]
        shr   r0, r3
        teste LU.EV1
        bnz   again
        and   r0, r4
        shl   r7, r0
        or    r0, r7
        st    r0, LU.TXD
fast_count:
        st    r2, [r5+32]
        ld    r7, [READS]
        addi  r7, 1
        st    r7, [READS]
        teste LU.EV1
        bnz   end
        djnz  r2, next              ; r2 was 0
        jmp   odd
fast_odd:
        mov   r0, r3
        and   r0, r4
        shl   r7, r0
        or    r0, r7
        st    r0, LU.TXD
        teste LU.EV1
        bnz   again
        jmp   fast_count
