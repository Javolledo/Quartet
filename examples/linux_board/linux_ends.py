"""Simulated Linux kernel drivers on the Raspberry Pi 5 side of the four wires.

Each driver mirrors the exact sequences, timings, tolerances, and software jitter of the
corresponding mainline Linux driver:
  - i2c-gpio / i2c-algo-bit (at24, lm75, rtc-ds1307)
  - w1-gpio / w1_io.c / w1_therm.c (DS18B20)
  - drivers/iio/humidity/dht11.c (DHT11)
  - drivers/media/rc/gpio-ir-recv.c + ir-nec-decoder.c (NEC IR remote)
"""
import random

from cocotb.simtime import get_sim_time
from cocotb.triggers import First
from common import delay

US = 1_000.0
MS = 1_000_000.0


def now_ns():
    return float(get_sim_time("ns"))


# ---------------------------------------------------------------------------
# 1. Linux i2c-gpio (drivers/i2c/algos/i2c-algo-bit.c)
# ---------------------------------------------------------------------------
class I2cGpioMaster:
    """Bit-banged I2C master matching Linux i2c-algo-bit.c with optional software jitter."""

    def __init__(self, sda, scl, *, delay_us=5.0, jitter_us=0.0, seed=1, report=None):
        self.sda, self.scl = sda, scl
        self.delay_us, self.jitter_us = delay_us, jitter_us
        self.rng = random.Random(seed)
        self.report = report

    async def _udelay(self, us):
        extra = self.rng.uniform(0.0, self.jitter_us) if self.jitter_us else 0.0
        await delay((us + extra) * US)

    async def _scl_hi(self):
        self.scl.open_drain(1)
        ok = await self.scl.wait_level(1, timeout_ns=1_000_000)
        if not ok and self.report:
            self.report.add("I2C-SCL", "SCL stuck low")
        await self._udelay(self.delay_us)

    async def _scl_lo(self):
        self.scl.open_drain(0)
        await self._udelay(self.delay_us / 2.0)

    async def start(self):
        self.sda.open_drain(0)
        await self._udelay(self.delay_us)
        self.scl.open_drain(0)

    async def repstart(self):
        self.sda.open_drain(1)
        await self._udelay(self.delay_us)
        await self._scl_hi()
        self.sda.open_drain(0)
        await self._udelay(self.delay_us)
        self.scl.open_drain(0)

    async def stop(self):
        self.sda.open_drain(0)
        await self._udelay(self.delay_us)
        await self._scl_hi()
        self.sda.open_drain(1)
        await self._udelay(self.delay_us)

    async def write_byte(self, byte):
        for bit in range(7, -1, -1):
            self.sda.open_drain((byte >> bit) & 1)
            await self._udelay(self.delay_us / 2.0)
            await self._scl_hi()
            self.scl.open_drain(0)
            await self._udelay(self.delay_us / 2.0)
        self.sda.open_drain(1)
        await self._udelay(self.delay_us / 2.0)
        await self._scl_hi()
        ack = self.sda.read() == 0
        self.scl.open_drain(0)
        await self._udelay(self.delay_us / 2.0)
        return ack

    async def read_byte(self, ack):
        self.sda.open_drain(1)
        val = 0
        for _ in range(8):
            await self._udelay(self.delay_us / 2.0)
            await self._scl_hi()
            val = (val << 1) | self.sda.read()
            self.scl.open_drain(0)
            await self._udelay(self.delay_us / 2.0)
        self.sda.open_drain(0 if ack else 1)
        await self._udelay(self.delay_us / 2.0)
        await self._scl_hi()
        self.scl.open_drain(0)
        await self._udelay(self.delay_us / 2.0)
        self.sda.open_drain(1)
        return val

    async def xfer(self, msgs):
        """Executes Linux i2c_msg list: [(addr, is_read, bytes_or_len), ...]. Returns list of read bytes."""
        reads = []
        for idx, (addr, is_read, payload) in enumerate(msgs):
            if idx == 0:
                await self.start()
            else:
                await self.repstart()
            ok = await self.write_byte((addr << 1) | int(bool(is_read)))
            if not ok:
                await self.stop()
                raise IOError(f"I2C NACK on address 0x{addr:02x}")
            if is_read:
                out = bytearray()
                for i in range(payload):
                    out.append(await self.read_byte(ack=(i < payload - 1)))
                reads.append(bytes(out))
            else:
                for b in payload:
                    if not await self.write_byte(b):
                        await self.stop()
                        raise IOError(f"I2C NACK on data byte 0x{b:02x} to 0x{addr:02x}")
        await self.stop()
        return reads

    async def probe(self, addr):
        try:
            await self.xfer([(addr, False, b"")])
            return True
        except IOError:
            return False

    async def write_reg(self, addr, reg, data):
        await self.xfer([(addr, False, bytes([reg]) + bytes(data))])

    async def read_reg(self, addr, reg, count):
        return (await self.xfer([(addr, False, bytes([reg])), (addr, True, count)]))[0]


# ---------------------------------------------------------------------------
# 2. Linux w1-gpio + w1_io.c + w1_therm.c
# ---------------------------------------------------------------------------
class W1GpioMaster:
    """Bit-banged 1-Wire master matching drivers/w1/w1_io.c timings + software jitter."""

    def __init__(self, dq, *, jitter_us=0.0, seed=1, report=None):
        self.dq = dq
        self.jitter_us = jitter_us
        self.rng = random.Random(seed)
        self.report = report

    def _j(self, base_us, max_extra=None):
        cap = self.jitter_us if max_extra is None else min(self.jitter_us, max_extra)
        return base_us + (self.rng.uniform(0.0, cap) if cap > 0 else 0.0)

    async def reset_bus(self):
        """w1_reset_bus(): 480 us low, release, wait 70 us, sample presence, wait 410 us."""
        self.dq.open_drain(0)
        await delay(self._j(480.0, 80.0) * US)
        self.dq.open_drain(1)
        await delay(self._j(70.0, 25.0) * US)
        present = self.dq.read() == 0
        await delay(410.0 * US)
        if self.dq.read() != 1 and self.report:
            self.report.add("W1-STUCK", "1-Wire bus still low after presence window")
        return present

    async def write_bit(self, bit):
        """w1_write_bit(): 1 -> 6 us low + 64 us high; 0 -> 60 us low + 10 us high."""
        self.dq.open_drain(0)
        if bit:
            await delay(self._j(6.0, 6.0) * US)
            self.dq.open_drain(1)
            await delay(self._j(64.0, 40.0) * US)
        else:
            await delay(self._j(60.0, 25.0) * US)
            self.dq.open_drain(1)
            await delay(self._j(10.0, 30.0) * US)

    async def read_bit(self):
        """w1_read_bit(): 6 us low, release, wait 9 us (total 15 us), sample, wait 55 us."""
        self.dq.open_drain(0)
        await delay(self._j(6.0, 3.0) * US)
        self.dq.open_drain(1)
        await delay(self._j(9.0, 8.0) * US)
        val = self.dq.read()
        await delay(self._j(55.0, 40.0) * US)
        return val

    async def write_byte(self, byte):
        for i in range(8):
            await self.write_bit((byte >> i) & 1)

    async def read_byte(self):
        val = 0
        for i in range(8):
            val |= (await self.read_bit()) << i
        return val

    async def search_rom(self, cmd=0xF0):
        """w1_search() for a single device (0xF0 Search ROM or 0xEC Alarm Search)."""
        if not await self.reset_bus():
            return None
        await self.write_byte(cmd)
        rom = 0
        for bit in range(64):
            b0 = await self.read_bit()
            b1 = await self.read_bit()
            if b0 == 1 and b1 == 1:
                return None                     # no device responded
            if b0 == 0 and b1 == 0:
                if self.report:
                    self.report.add("W1-SRCH", f"unexpected collision at bit {bit}")
                return None
            await self.write_bit(b0)
            rom |= b0 << bit
        return rom.to_bytes(8, "little")


# ---------------------------------------------------------------------------
# 3. Linux drivers/iio/humidity/dht11.c
# ---------------------------------------------------------------------------
class Dht11KernelDriver:
    """Faithful model of drivers/iio/humidity/dht11.c including edge counting and threshold decoding."""
    EDGES_PREAMBLE = 2
    BITS_PER_READ = 40
    EDGES_PER_READ = 2 * BITS_PER_READ + EDGES_PREAMBLE + 1     # 83
    THRESHOLD_NS = 49_000.0                                     # DHT11_THRESHOLD

    def __init__(self, dq, *, start_ms=18.5, irq_jitter_ns=0.0, seed=1, report=None):
        self.dq = dq
        self.start_ms = start_ms
        self.irq_jitter_ns = irq_jitter_ns
        self.rng = random.Random(seed)
        self.report = report

    async def read(self, timeout_ms=25.0):
        """Sends start pulse, captures GPIO edges, checks datasheet timings, and runs dht11_decode()."""
        self.dq.open_drain(0)
        await delay(self.start_ms * MS)
        self.dq.open_drain(1)
        # Wait for the pull-up release before arming edge IRQ (matches gpiod_direction_input -> request_irq).
        await self.dq.wait_level(1, timeout_ns=100_000)

        edges = []
        deadline = now_ns() + timeout_ms * MS
        while len(edges) < self.EDGES_PER_READ:
            left = deadline - now_ns()
            if left <= 0:
                break
            res = await First(self.dq.change(), delay(left))
            if not hasattr(res, "signal"):
                break
            jitter = self.rng.uniform(-self.irq_jitter_ns, self.irq_jitter_ns) if self.irq_jitter_ns else 0.0
            edges.append((now_ns() + jitter, self.dq.read()))

        if len(edges) < self.EDGES_PER_READ - 1:
            if self.report:
                self.report.add("DHT-EDGES", f"only {len(edges)} edges captured (need {self.EDGES_PER_READ})")
            return None

        # Verify preamble widths (80 us low, 80 us high, spec 75-85 us)
        if self.report and len(edges) >= 3:
            resp_low_us = (edges[1][0] - edges[0][0]) / US
            resp_hi_us = (edges[2][0] - edges[1][0]) / US
            self.report.at_least("DHT-PRE-LO", resp_low_us, 65.0)
            self.report.at_most("DHT-PRE-LO", resp_low_us, 95.0)
            self.report.at_least("DHT-PRE-HI", resp_hi_us, 65.0)
            self.report.at_most("DHT-PRE-HI", resp_hi_us, 95.0)

        # Decode exactly as dht11_decode() does: offset tries EDGES_PREAMBLE down to 0
        # edges[0] = fall (resp low start), edges[1] = rise (resp high start), edges[2] = fall (bit 0 low start),
        # edges[3] = rise (bit 0 high start), edges[4] = fall (bit 0 high end) -> high width = edges[offset+2*i+2] - edges[offset+2*i+1]
        offset = self.EDGES_PREAMBLE
        bits = []
        for i in range(self.BITS_PER_READ):
            idx_rise = offset + 2 * i + 1
            idx_fall = offset + 2 * i + 2
            if edges[idx_rise][1] != 1 or edges[idx_fall][1] != 0:
                if self.report:
                    self.report.add("DHT-POL", f"bad edge polarity at bit {i}")
                return None
            low_ns = edges[idx_rise][0] - edges[idx_rise - 1][0]
            hi_ns = edges[idx_fall][0] - edges[idx_rise][0]
            if self.report:
                self.report.at_least("DHT-BIT-LO", low_ns / US, 40.0)
                self.report.at_most("DHT-BIT-LO", low_ns / US, 65.0)
            bit = 1 if hi_ns > self.THRESHOLD_NS else 0
            if self.report:
                if bit == 0:
                    self.report.at_least("DHT-BIT0", hi_ns / US, 18.0)
                    self.report.at_most("DHT-BIT0", hi_ns / US, 36.0)
                else:
                    self.report.at_least("DHT-BIT1", hi_ns / US, 60.0)
                    self.report.at_most("DHT-BIT1", hi_ns / US, 82.0)
            bits.append(bit)

        def byte_at(k):
            v = 0
            for b in bits[k:k + 8]:
                v = (v << 1) | b
            return v

        hum_int, hum_dec, temp_int, temp_dec, csum = (byte_at(8 * j) for j in range(5))
        if ((hum_int + hum_dec + temp_int + temp_dec) & 0xFF) != csum:
            if self.report:
                self.report.add("DHT-CSUM", f"bad checksum {csum:02x}")
            return None
        if not (hum_int >= 4 and hum_dec == 0 and temp_dec == 0):
            if self.report:
                self.report.add("DHT-FMT", f"rejected by dht11.c format check: {hum_int}.{hum_dec}, {temp_int}.{temp_dec}")
            return None
        # Wait for the trailing 50 us low to finish and wire to return idle high
        await self.dq.wait_level(1, timeout_ns=200_000)
        return hum_int, temp_int


# ---------------------------------------------------------------------------
# 4. Linux drivers/media/rc/gpio-ir-recv.c + ir-nec-decoder.c
# ---------------------------------------------------------------------------
class NecIrKernelDecoder:
    """Faithful model of gpio-ir-recv.c (active_low=1) + ir-nec-decoder.c."""
    UNIT_US = 563.0                             # NEC_UNIT in ir-nec-decoder.c
    MARGIN_US = 281.5                           # NEC_UNIT / 2

    def __init__(self, dq, *, irq_jitter_us=0.0, seed=1, report=None):
        self.dq = dq
        self.irq_jitter_us = irq_jitter_us
        self.rng = random.Random(seed)
        self.report = report

    @classmethod
    def _eq(cls, dur, target, margin=None):
        m = cls.MARGIN_US if margin is None else margin
        return abs(dur - target) <= m

    async def receive_frame(self, timeout_ms=100.0, trailer_timeout_ms=8.0):
        """Captures one active-low IR burst train and runs the ir_nec_decode state machine.
        Returns ('nec', scancode) or ('necx', raw24) or ('repeat', None), or None on error."""
        # Wait for falling edge (start of header pulse)
        if not await self.dq.wait_level(0, timeout_ns=timeout_ms * MS):
            if self.report:
                self.report.add("IR-TIMEOUT", "no IR header pulse seen")
            return None

        events = []                             # list of (is_pulse, duration_us)
        prev_t = now_ns()
        prev_pulse = True                       # active low: 0 = pulse
        while True:
            # Wait for next edge or trailer space timeout (8 ms > 4.5 ms header space)
            timeout = trailer_timeout_ms * MS if not prev_pulse else 20.0 * MS
            res = await First(self.dq.change(), delay(timeout))
            now = now_ns()
            jitter = self.rng.uniform(-self.irq_jitter_us, self.irq_jitter_us) if self.irq_jitter_us else 0.0
            dur_us = (now - prev_t) / US + jitter
            events.append((prev_pulse, dur_us))
            if not hasattr(res, "signal"):
                break
            prev_t = now
            prev_pulse = (self.dq.read() == 0)

        return self.decode(events)

    def decode(self, events):
        """Runs the exact Linux ir_nec_decode() state machine over (is_pulse, dur_us) pairs."""
        state = "INACTIVE"
        bits = 0
        count = 0
        is_repeat = False

        for pulse, dur in events:
            if state == "INACTIVE":
                if not pulse:
                    continue
                if not self._eq(dur, 16 * self.UNIT_US, 2 * self.UNIT_US):
                    if self.report:
                        self.report.add("IR-HDR-P", f"header pulse {dur:.1f} us != 9000 us")
                    return None
                state = "HEADER_SPACE"
                count = 0
                bits = 0
                is_repeat = False
            elif state == "HEADER_SPACE":
                if pulse:
                    if self.report:
                        self.report.add("IR-SEQ", "expected space after header")
                    return None
                if self._eq(dur, 8 * self.UNIT_US, self.UNIT_US):
                    state = "BIT_PULSE"
                elif self._eq(dur, 4 * self.UNIT_US, self.UNIT_US):
                    is_repeat = True
                    state = "TRAILER_PULSE"
                else:
                    if self.report:
                        self.report.add("IR-HDR-S", f"header space {dur:.1f} us")
                    return None
            elif state == "BIT_PULSE":
                if not pulse or not self._eq(dur, self.UNIT_US):
                    if self.report:
                        self.report.add("IR-BIT-P", f"bit {count} pulse {dur:.1f} us")
                    return None
                state = "BIT_SPACE"
            elif state == "BIT_SPACE":
                if pulse:
                    if self.report:
                        self.report.add("IR-SEQ", "expected bit space")
                    return None
                if self._eq(dur, 3 * self.UNIT_US):
                    bits |= 1 << count
                elif not self._eq(dur, self.UNIT_US):
                    if self.report:
                        self.report.add("IR-BIT-S", f"bit {count} space {dur:.1f} us")
                    return None
                count += 1
                state = "TRAILER_PULSE" if count == 32 else "BIT_PULSE"
            elif state == "TRAILER_PULSE":
                if not pulse or not self._eq(dur, self.UNIT_US):
                    if self.report:
                        self.report.add("IR-TRL-P", f"trailer pulse {dur:.1f} us")
                    return None
                state = "TRAILER_SPACE"
            elif state == "TRAILER_SPACE":
                if pulse or dur < 4 * self.UNIT_US - self.MARGIN_US:
                    if self.report:
                        self.report.add("IR-TRL-S", f"trailer space {dur:.1f} us")
                    return None
                if is_repeat:
                    return ("repeat", None)
                addr = bits & 0xFF
                not_addr = (bits >> 8) & 0xFF
                cmd = (bits >> 16) & 0xFF
                not_cmd = (bits >> 24) & 0xFF
                if ((cmd ^ not_cmd) & 0xFF) != 0xFF:
                    if self.report:
                        self.report.add("IR-CMD-INV", f"cmd 0x{cmd:02x} vs ~cmd 0x{not_cmd:02x}")
                    return None
                if ((addr ^ not_addr) & 0xFF) == 0xFF:
                    return ("nec", (addr << 8) | cmd)
                return ("necx", (addr << 16) | (not_addr << 8) | cmd)

        if self.report:
            self.report.add("IR-INCOMPLETE", f"ended in state {state} after {count} bits")
        return None
