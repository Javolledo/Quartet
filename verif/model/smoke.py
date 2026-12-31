"""C ABI smoke test and deterministic program image export using only ctypes."""
import ctypes as ct
from pathlib import Path
import sys

U8, U16, U32 = ct.c_uint8, ct.c_uint16, ct.c_uint32
Ptr = ct.c_void_p
Memory = U16 * 1024
Fabric = ct.CFUNCTYPE(U16, Ptr, U32, U8, ct.POINTER(U16), U8)

class Input(ct.Structure):
    _fields_ = [(k, U16) for k in ("pins", "address", "data")] + [
        (k, U8) for k in ("valid", "write", "cluster", "dropped")]

class Output(ct.Structure):
    _fields_ = [(k, U16) for k in ("level", "enable", "data")] + [
        (k, U8) for k in ("grant", "irq")]

lib = ct.CDLL(str(Path(__file__).with_name("libquartet.so").resolve()))

def bind(name, result, *args):
    fn = getattr(lib, "q_" + name)
    fn.restype = result
    fn.argtypes = args
    return fn

create = bind("create", Ptr, ct.c_uint, ct.c_uint, ct.c_uint)
destroy = bind("destroy", None, Ptr)
reset = bind("reset", None, Ptr)
attach = bind("attach", ct.c_int, Ptr, ct.c_uint, ct.c_uint, Fabric, Ptr)
step = bind("step", None, Ptr, ct.POINTER(Input), ct.POINTER(Output))
read = bind("read", ct.c_int, Ptr, ct.c_char_p, ct.POINTER(U32))
generate = bind("generate", None, U32, ct.c_uint, ct.POINTER(U16), ct.POINTER(U16))

def smoke():
    model = create(2, 16, 39)
    assert model
    out, value = Output(), U32()
    calls = []

    @Fabric
    def callback(ctx, inputs, enable, cfg, resetting):
        calls.append((inputs, enable, resetting))
        return 0

    try:
        assert attach(model, 1, 0, callback, None)
        for addr, data in [(0x800, 0x80c0), (0x600, 1)]:
            step(model, Input(address=addr, data=data, valid=1, write=1), out)
            assert out.grant
        for _ in range(3):
            step(model, Input(), out)
        assert out.level == out.enable == 1
        assert read(model, b"c0.t0.pc", value) and value.value == 1
        assert calls[0][-1] and len(calls) == 6
        reset(model)
        assert read(model, b"time", value) and value.value == 0
        assert read(model, b"c0.prog0", value) and value.value == 0x80c0
        print("PASS ctypes")
    finally:
        destroy(model)

if __name__ == "__main__":
    if len(sys.argv) == 1:
        smoke()
    else:
        seed, cluster, kind = sys.argv[1:]
        program, data = Memory(), Memory()
        generate(int(seed, 0), int(cluster), program, data)
        for word in {"prog": program, "data": data}[kind]:
            print(f"{word:04x}")
