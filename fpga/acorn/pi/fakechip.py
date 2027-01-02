"""The chip and the four wires of the dry run. It answers the JTAG scans that acorn.Card makes, keeps a memory, and
does of the programs only what the host and the drivers can see: rings of the UART, registers, a flash image.

It runs no program. The chip itself is checked by fpga/acorn/sim and by the test bench."""
import acorn
import board as lb
import card_flash
import spi_flash
from acorn import C_FLASH, C_OD, C_ON, C_SEL, GPIO, PINS, REG_W, STATUS, USER1, USER2, WIRES
from quartet import isa
from rig import CHIP_INPUTS
from uart import RX_HEAD, RX_RING, RX_SIZE, RX_TAIL, TX_HEAD, TX_RING, TX_SIZE, TX_TAIL

LEVEL, ENABLE = isa.PIN_LEVEL, isa.PIN_ENABLE
GUARD_HOLDS = "guard-holds"                     # the guard keeps the flash for ever once it has had it
SCAN_S = 0.0003                                 # a guess: the round trip to OpenOCD, besides the bits
TCK_HZ = 600_000                                # a guess, T0 measures it
MISO_NS = 26                                    # the way to the flash of the card and back: between the samples of run 5


class Wires:
    """Level of each Pi wire from what drives it. pi(gpio) says how the Pi holds it: (level or None, pull)."""

    def __init__(self, chip, pi):
        self.chip, self.pi, self.fights = chip, pi, []

    def pin_of(self, wire):
        """The pin of the chip behind a wire, or None."""
        n, control = WIRES.index(wire), self.chip.control
        on = control >> C_ON + n & 1 or self.chip.fault("no-release")
        return PINS[control >> C_SEL + 5 * n & 31] if on else None

    def chip_side(self, wire):
        """The level that the chip drives onto the wire, or None."""
        pin = self.pin_of(wire)
        if pin is None or pin in CHIP_INPUTS:
            return None
        word = self.chip.pin_words.get(pin, 0)
        level = int(bool(word & LEVEL))
        if pin.startswith("uio"):
            open_drain = word >> isa.PIN_ENABLE_SHIFT & 3 == 3
            if not (not level if open_drain else word & ENABLE):
                return None
            level = 0 if open_drain else level
        if self.chip.control >> C_OD + WIRES.index(wire) & 1 and level:
            return None
        return level

    def level(self, wire):
        gpio = GPIO[wire]
        chip = self.chip_side(wire)
        driven, _ = self.pi(gpio)
        if chip is not None and driven is not None:
            self.fights.append("%s: the chip and GPIO%d both drive" % (wire, gpio))
        if self.chip.fault("stuck-wire") and wire == "H5":
            return 0
        if chip is not None or driven is not None:
            return chip if chip is not None else driven
        return 1                                # the pull-up of the FPGA, also against the pull-down of the Pi

    def check(self):
        for wire in WIRES:
            self.level(wire)


class FakeChip:
    def __init__(self, world, hz):
        self.world, self.fault, self.hz = world, world.fault, hz
        self.memory, self.pin_words = {}, {}
        self.control, self.loaded = 0, False
        self.trespasses = 0                     # scans that change the design of somebody else
        self.sum, self.kinds = 0, ()
        self.wires = Wires(self, world.pi_side)
        self.to_chip, self.budget = bytearray(), [0.0, 0.0]
        self.remote = []                        # scancodes on their way
        self.flash_closed, self.selection = 0, b""     # the guard, and what the flash of the card got since CS fell
        self.flash_orders = []                  # all that it got
        self.flash_scans = 0                    # scans with the flash in hand
        self.taken = 0                          # words that the listener has of this capture

    # -- JTAG ---------------------------------------------------------------------------
    def scan(self, ir, data, bits):
        self.world.scans += 1
        self.world.bits += bits
        if self.control >> C_FLASH & 1:
            self.flash_scans += 1
        self.world.scanned()
        self.world.advance(SCAN_S + bits / (60_000 if self.fault("slow-jtag") and self.kind("target") else TCK_HZ))
        if not self.loaded:
            self.trespasses += ir == USER1 or ir == USER2 and data >> REG_W - 1 & 1
            return 0
        if ir == USER2:
            answer = self.status()
            if data >> REG_W - 1 & 1:
                self.control = data & (1 << 62) - 1
                if self.fault("wire-held") and self.world.pio_open and self.control >> C_ON & 1:    # J2 goes to uio0, which the chip drives
                    self.control &= ~(31 << C_SEL)
                    self.pin_words["uio0"] = ENABLE | LEVEL
                if not self.control >> C_FLASH and self.fault("guard-forgets"):
                    self.flash_closed = 0
                if self.control & 1:
                    self.reset()
                self.wires.check()
            return answer
        assert ir == USER1
        return acorn.spi_to_scan(self.host(acorn.scan_to_spi(data, bits // 8)))

    def status(self):
        values = {"magic": acorn.MAGIC, "clk_div": acorn.VCO_HZ // self.hz, "control": self.control & (1 << C_FLASH) - 1,
                  "flash_on": self.control >> C_FLASH, "flash_here": 1,
                  "flash_ready": self.control >> C_FLASH | (self.fault(GUARD_HOLDS) and self.flash_scans > 0),
                  "flash_closed": self.flash_closed, "flash_started": 1,
                  "uio": sum(self.uio_in(n) << n for n in range(8)),
                  "uo": sum(int(bool(self.pin_words.get("uo%d" % n, 0) & LEVEL)) << n for n in range(8))}
        return sum(value << STATUS[name][0] for name, value in values.items())

    def host(self, data):
        words = [data[i] << 8 | data[i + 1] for i in range(0, len(data), 2)]
        command, rest = words[0], words[1:]
        cluster, address = command >> 12 & 7, command & 0xFFF
        if command & 0x8000:
            for i, word in enumerate(rest):
                self.write(cluster, address + i, word)
            return bytes(len(data))
        answer = [0, 0] + [self.read(cluster, address + i) for i in range(len(rest) - 1)]
        return b"".join(word.to_bytes(2, "big") for word in answer)

    # -- memory and registers ---------------------------------------------------------------
    def reset(self):
        """After a reset the memories may hold anything: block RAM can lose words in it. Here they lose all of them, so a
        test that counts on what was there fails."""
        self.pin_words, self.kinds, self.to_chip = {}, (), bytearray()
        self.memory = {at: word ^ 0xA5C3 for at, word in self.memory.items()}
        for c in (0, 1):
            self.memory[c, isa.sys_address("RUN")] = 0

    def get(self, cluster, address):
        return self.memory.get((cluster, address), 0)

    def put(self, cluster, address, word):
        self.memory[cluster, address] = word & 0xFFFF

    def read(self, cluster, address):
        ticks = int(self.world.t * (self.hz - (1_000_000 if self.fault("slow-clock") else 0)))
        if cluster == isa.CHIP:
            fixed = {isa.CHIP_ID: isa.ID_VALUE, isa.CHIP_SIZE: 0x0102, isa.CHIP_SUM: self.sum, isa.CHIP_HERR: 0}
            return fixed.get(address, 0)
        if address == isa.sys_address("TIMEL"):
            return ticks & 0xFFFF
        if address == isa.sys_address("TIMEH"):
            return ticks >> 16 & 0xFFFF
        if address == isa.sys_address("PINS"):
            return self.sys_pins()
        value = self.get(cluster, address)
        if self.fault("wrong-bit") and cluster == 1 and address == isa.data_address(0, 700):
            value ^= 4
        return value

    def write(self, cluster, address, word):
        if cluster == isa.CHIP and address == isa.CHIP_SUM:
            self.sum = word
            return
        self.sum = self.sum + word & 0xFFFF
        if cluster == isa.CHIP:
            if isa.CHIP_PIN0 <= address < isa.CHIP_PIN0 + len(isa.DRIVE_PINS):
                self.pin_words[isa.DRIVE_PINS[address - isa.CHIP_PIN0]] = word
                self.wires.check()
            return
        if address in (isa.sys_address("ERR"), isa.sys_address("ERR2")):
            word = self.get(cluster, address) & ~word       # write 1 to clear
        self.put(cluster, address, word)
        if self.kind("spi-listen") and address == isa.sys_address("MAIL"):
            self.taken = 0
            self.put(0, isa.data_address(1), isa.data_address(1) + 13)
        if address == isa.sys_address("HEV"):
            self.put(cluster, address, 0)
        if self.kind("card-flash") and address == isa.sys_address("MAIL") and self.get(0, 0):
            self.card_flash()
        if "ir" in self.kinds and cluster == lb.SLOT_CLUSTER and address == isa.data_address(lb.SLOT_THREAD, lb.NEC_GO):
            self.send_infrared(word)

    # -- pins -------------------------------------------------------------------------------------
    def wired(self, pin):
        return next((wire for wire in WIRES if self.wires.pin_of(wire) == pin), None)

    def uio_in(self, n):
        pin = "uio%d" % n
        word = self.pin_words.get(pin, 0)
        open_drain = word >> isa.PIN_ENABLE_SHIFT & 3 == 3
        if (not word & LEVEL) if open_drain else word & ENABLE:
            return 0 if open_drain else int(bool(word & LEVEL))
        wire = self.wired(pin)
        return self.wires.level(wire) if wire else 1

    def sys_pins(self):
        value = sum(self.uio_in(n) << n for n in range(8))
        for i, name in enumerate(isa.READ_PINS[8:13]):
            wire = self.wired(name)
            value |= (self.wires.level(wire) if wire else 0) << 8 + i
        return value

    def connected(self, **pins):
        """Whether each wire named is on its pin: connected(J2="ui3")."""
        return all(self.wires.pin_of(wire) == pin for wire, pin in pins.items())

    # -- what the programs do ------------------------------------------------------------------------
    def kind(self, name):
        return next((k for k in self.kinds if k.split(":")[0] == name), None)

    def loaded_board(self, kinds):
        """After a load through the host port: these programs run. Their pins drive as after the load."""
        before, self.kinds = self.kinds, kinds
        if self.kind("uart") and not any(k.startswith("uart") for k in before):
            self.pin_words["uio0"] = ENABLE | LEVEL
        self.wires.check()

    def advance(self, seconds):
        """The serial line moves its bytes at its own pace."""
        uart = self.kind("uart")
        if not uart:
            self.budget = [0.0, 0.0]
            return
        baud = int(uart.split(":")[1])
        tail, head = self.get(0, TX_TAIL), self.get(0, TX_HEAD)
        queued = [head - tail & 0xFFFF, len(self.to_chip)]
        for way in (0, 1):
            self.budget[way] = min(self.budget[way] + seconds * baud / 10, queued[way])
        for _ in range(int(self.budget[0])):
            word = self.get(0, TX_RING + tail % TX_SIZE)
            tail = tail + 1 & 0xFFFF
            if self.connected(K2="uio0"):
                self.world.from_chip(word >> 1 & 0xFF, baud)
        self.put(0, TX_TAIL, tail)
        count = int(self.budget[1])
        for byte in self.to_chip[:count]:
            if not self.connected(J2="ui3"):
                continue
            head = self.get(0, RX_HEAD)
            if head - self.get(0, RX_TAIL) & 0xFFFF >= RX_SIZE:
                self.put(0, 4, self.get(0, 4) + 1)                  # LOST
                continue
            self.put(0, RX_RING + head % RX_SIZE, byte | 0x100)     # the stop bit above the data
            self.put(0, RX_HEAD, head + 1)
        del self.to_chip[:count]
        self.budget = [self.budget[0] % 1, self.budget[1] % 1]

    def registers(self, address):
        """The 256 registers of the I2C target at this address, or None if nobody answers."""
        target = self.kind("target")
        if not target or not self.connected(H5="uio2", J5="uio3"):
            return None
        old = int(target.split(":")[1]) ^ 7
        if address != int(target.split(":")[1]) and not (self.fault("old-sensor") and address == old):
            return None
        thread = 2 if self.kind("uart") else 0
        base = isa.data_address(thread, 128)
        return b"".join(self.get(0, base + i).to_bytes(2, "big") for i in range(128))

    def set_register(self, address, register, value):
        thread = 2 if self.kind("uart") else 0
        at = isa.data_address(thread, 128 + register // 2)
        word = self.get(0, at)
        self.put(0, at, word & 0xFF00 | value if register & 1 else word & 0x00FF | value << 8)

    def flash_answers(self):
        stopped = not self.get(0, isa.sys_address("RUN")) & 1
        if stopped and not self.fault("flash-alive"):
            return False
        return bool(self.kind("flash")) and self.connected(J5="ui3", J2="ui4", H5="ui5", K2="uio0")

    def flash(self):
        base = isa.data_address(0, spi_flash.IMAGE)
        return bytes(byte for i in range(512) for byte in spi_flash.unpair(self.get(0, base + i)))

    def set_flash(self, data):
        for i in range(0, len(data), 2):
            self.put(0, isa.data_address(0, spi_flash.IMAGE) + i // 2, spi_flash.pair(data[i], data[i + 1]))

    def card_flash(self):
        """One part of a transfer of examples/spi/spi.s, with flash_late.v: words of 16 bits in the page of thread 0."""
        _, txc, count, flags, div = (self.get(0, i) for i in range(5))
        if not flags & 4:
            self.selection = b""
        late = txc >> isa.TXC_TAG_SHIFT & 3
        sent = b"".join(self.get(0, 8 + i).to_bytes(2, "big") for i in range(count))
        before, self.selection = len(self.selection), self.selection + sent[:max(0, 4 - len(self.selection))] + bytes(
            len(sent) - max(0, min(len(sent), 4 - len(self.selection))))
        back = self.flash_answer(before, len(sent))
        taken = card_flash.back_ns(self.hz, div, late)
        if taken < MISO_NS + 20 * self.fault("card-flash-late") and not self.fault("card-flash-easy"):
            # every bit is the one before it
            back = (int.from_bytes(back, "big") >> 1).to_bytes(len(back), "big")
        for i in range(count):
            self.put(0, 8 + i, back[2 * i] << 8 | back[2 * i + 1])
        self.put(0, 3, flags & ~16)
        self.put(0, 0, 0)

    def flash_answer(self, before, count):
        """The bytes of MISO from number `before` of this selection."""
        nobody = b"\xff" * count
        order, on = self.selection[0], self.control >> C_FLASH
        if not on:
            return nobody if not self.fault("card-flash-on") else (b"\xff\x01\x02\x19" + nobody)[before:before + count]
        if order not in (0x9F, 0x05, 0x03) and not self.fault("guard-open"):
            self.flash_closed = 1
        if self.flash_closed:
            return nobody
        if before == 0:
            self.flash_orders.append(order)
        if order == 0x9F:
            identity = bytes.fromhex("ff01021a4d0180" if self.fault("card-flash-id") else "ff0102194d0180")
            return (identity + nobody)[before:before + count]
        if order == 0x05:
            status = 2 * self.fault("card-flash-wel") + 1 * self.fault("card-flash-wip")
            return bytes([0] + [status] * (before + count))[before:before + count]
        if order != 0x03:
            return bytes(count)
        start = int.from_bytes(self.selection[1:4], "big") + before - 4
        data = bytearray(self.world.reference[max(start, 0):start + count])
        data = bytearray(count - len(data)) + data if before == 0 else data
        if self.fault("card-flash-bit") and start <= 0x400010 < start + count and self.get(0, 4) == 3:
            data[0x400010 - start] ^= 1
        if self.fault("card-flash-far") and start <= 0x1F0000 < start + count:
            data[0x1F0000 - start] ^= 1
        return bytes(data)

    def outside_clock(self, first, second, rate):
        """What the two programs of examples/external_clock make of these bits. Nothing without a clock."""
        if not self.connected(H5="ui3") and not self.fault("pio-deaf"):
            return
        line = self.kind("spi-listen") or self.kind("i2s")
        page, second_page = isa.data_address(0), isa.data_address(1)
        where, room = self.get(0, page), self.get(0, page + 1)
        wrong = self.fault("pio-bit") and rate == 10e6 or self.fault("pio-25") and rate == 25e6
        if line == "i2s":
            words = [int("".join(map(str, second[at:at + 16])), 2) for at in range(0, len(second), 16)]
            sides = [0] + first
            begin = next(n for n in range(2, len(words)) if sides[16 * n - 1] and not sides[16 * n])
            taken = words[begin:begin + room]
            for n, word in enumerate(taken):
                self.put(0, where + n, word ^ (4 if wrong and n == 9 else 0))
            if len(taken) == room:
                self.put(0, isa.sys_address("HEV"), 1)
            return
        if not self.connected(J5="ui5") and not self.fault("pio-deaf"):
            return
        entry = self.get(0, second_page) if self.taken else second_page + 13
        for at in range(0, len(first), 8):
            self.put(0, where + self.taken, sum(a << 2 * (7 - n) | b << 2 * (7 - n) + 1 for n, (a, b) in enumerate(zip(first[at:at + 8], second[at:at + 8]))) ^ 4 * (wrong and at == 8))
            self.taken += 1
        for n, word in enumerate((0, 0, where + self.taken), entry + 3):
            self.put(0, n, word)
        self.put(0, second_page, entry + 3)

    def send_infrared(self, sequence):
        page = isa.data_address(lb.SLOT_THREAD)
        address, command = (self.get(lb.SLOT_CLUSTER, page + at) & 0xFF for at in (lb.NEC_ADDR, lb.NEC_CMD))
        if self.connected(H5="uio3"):
            self.remote.append(address << 8 | command)
        self.put(lb.SLOT_CLUSTER, page + lb.NEC_DONE, sequence)
