"""Differential replay. The oracle steps the public C ABI once per rising edge."""
import ctypes as ct
from random import Random
from build import HERE, native, fabric
from model import library, Ops

W, B, P = ct.c_uint16, ct.c_uint8, ct.c_void_p
Memory = W * 1024


class Input(ct.Structure):
    _fields_ = [(k, W) for k in ("pins", "address", "data")] + [
        (k, B) for k in ("valid", "write", "cluster", "dropped")]


class Output(ct.Structure):
    _fields_ = [(k, W) for k in ("level", "enable", "data")] + [(k, B) for k in ("grant", "irq")]


def initialize(seed, clusters, ctx):
    m = lib.q_create(clusters, 16, 39)
    out = Output()

    def write(c, a, v):
        lib.q_step(m, Input(0, a, v, 1, 1, c), out)
        assert out.grant

    for c in range(clusters):
        prog, data = Memory(), Memory()
        lib.q_generate(seed, c, prog, data)
        for a in range(1024):
            write(c, a, data[a])
            write(c, 0x800+a, prog[a])
        write(c, 0x603, 0x1ff)
        write(c, 0x408, 0x3210)
        write(c, 0x405, 0x80)
    for pin in range(14):
        # Four independently observable fabric bits plus ten thread drivers.
        write(7, 16+pin, (pin % clusters)*4 | (8+16*pin if pin < 4 else 0))
    for c in range(clusters):
        private = fab.create()
        ctx.append(private)
        assert lib.q_attach_stateful(m, c, 0, fab.tick, private, ops)
    return m, out


def compare(seed, clocks):
    rng = Random(seed)
    clusters = 1 + seed % 2
    contexts = []
    ref, out = initialize(seed, clusters, contexts)
    dut, _ = initialize(seed, clusters, contexts)
    engine = lib.engine_new(dut)
    edge = rewinds = spans = 0
    inp = Input()
    raw = first = second = change_at = 0
    prev = (out.level, out.enable, out.irq)
    # Start clusters through the same grant mechanism. A new request may
    # coincide with an asynchronous transition or remain pending for a span.
    starts = list(range(clusters))
    while edge < clocks:
        if edge == change_at:
            raw = rng.randrange(8192)
            lib.change(engine, raw, 0, 0)
            change_at = edge + rng.randint(1, 20)
        if not inp.valid and (starts or rng.randrange(8) == 0):
            if starts:
                c, a, w, data = starts.pop(), 0x600, 1, 15
            else:
                c = rng.randrange(clusters)
                a = rng.choice((0x606, 0x607, 0x608, 0x605, 0x60b, rng.randrange(1024)))
                w, data = rng.randrange(2), rng.randrange(65536)
            inp = Input(0, a, data, 1, w, c)
            lib.request(engine, w << 15 | c << 12 | a, data)
        n = lib.predict(engine, 128, None, 0, 0)
        assert n
        take = min(n, change_at-edge, clocks-edge)
        if take < n:
            rewinds += 1
        got = lib.commit_span(engine, take)
        spans += 1
        for offset in range(1, take+1):
            inp.pins = second
            lib.q_step(ref, inp, out)
            second, first = first, raw
            # Every omitted clock must equal the preceding pin values, with
            # no IRQ change or grant. Compare the full result on event clocks.
            expected = (out.level, out.enable, out.irq)
            if offset < take:
                assert expected == prev and not out.grant, (seed, edge, offset, expected, prev)
            else:
                actual = got & 65535, got >> 16 & 65535, got >> 32 & 1
                assert actual == expected, (seed, edge, offset, actual, expected)
                assert (got >> 33 & 1, got >> 34) == (out.grant, out.data)
            if out.grant:
                inp.valid = 0
            prev = expected
        edge += take
    lib.engine_free(engine)
    for m in (dut, ref):
        lib.q_destroy(m)
    for ctx in contexts:
        fab.drop(ctx)
    return spans, rewinds


def test_private_state():
    # Verify the generated function against known bits, independently of q_step.
    ctx = fab.create()
    for x, expected in [(1, 1), (0, 2), (1, 5), (1, 11)]:
        assert fab.tick(ctx, x, 1, None, 0) & 15 == expected
    assert fab.tick(ctx, 1, 0, None, 0) == 0
    assert fab.tick(ctx, 0, 1, None, 0) & 15 == 0
    m = lib.q_create(1, 16, 39)
    assert lib.q_attach(m, 0, 0, fab.tick, ctx)
    assert not lib.q_save(m)  # unknown ownership
    assert lib.q_attach_stateful(m, 0, 0, fab.tick, ctx, ops)
    fab.tick(ctx, 1, 1, None, 0)
    snap = lib.q_save(m)
    assert snap
    for _ in range(8):
        fab.tick(ctx, 0, 1, None, 0)
    assert lib.q_restore(m, snap)
    assert fab.tick(ctx, 0, 1, None, 0) & 15 == 2
    assert lib.q_attach(m, 0, 0, None, None)
    assert not lib.q_restore(m, snap)
    lib.q_snapshot_destroy(snap)
    lib.q_destroy(m)
    fab.drop(ctx)


if __name__ == "__main__":
    lib = library(native())
    lib.q_generate.argtypes = [ct.c_uint, ct.c_uint, Memory, Memory]
    lib.q_step.argtypes = [P, ct.POINTER(Input), ct.POINTER(Output)]
    lib.q_save.argtypes, lib.q_save.restype = [P], P
    lib.q_attach.argtypes = [P, ct.c_uint, ct.c_uint, P, P]
    lib.q_restore.argtypes = [P, P]
    lib.q_snapshot_destroy.argtypes = [P]
    fab = ct.CDLL(str(fabric(HERE / "tests/fabric.v")))
    fab.create.restype = P
    fab.drop.argtypes = [P]
    fab.tick.argtypes, fab.tick.restype = [P, ct.c_uint32, B, P, B], W
    ops = Ops(*(ct.cast(getattr(fab, k), P) for k, _ in Ops._fields_))
    test_private_state()
    results = [compare(i, 16384) for i in range(16)]
    print("PASS 16 seeds, 262144 clocks, %d spans, %d rewinds" % tuple(map(sum, zip(*results))))
