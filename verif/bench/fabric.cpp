#include "fabric.cc"
#include "quartet.h"
#include <new>
using Top = cxxrtl_design::p_fabric;
#if STATE_BITS
using Bits = decltype(Top::p_stateIn);
#else
struct Bits {};
#endif
extern "C" {
void *create() { return new Bits; }
void *clone_state(const void *src) { return new (std::nothrow) Bits(*static_cast<const Bits *>(src)); }
void copy_state(void *dst, const void *src) { *static_cast<Bits *>(dst) = *static_cast<const Bits *>(src); }
void drop(void *ctx) { delete static_cast<Bits *>(ctx); }
uint16_t tick(void *ctx, uint32_t x, uint8_t enabled, const uint16_t *, uint8_t reset) {
    auto &state = *static_cast<Bits *>(ctx);
    if (reset || !enabled) state = Bits{};
    if (reset || !enabled) return 0;
    Top f;
#if STATE_BITS
    f.p_stateIn = state;
#endif
    f.p_clk.set(false);
    f.p_pin.set<unsigned>(x & 15);
    f.p_tx__bit.set<bool>(x & 16);
    f.p_tx__end.set<bool>(x & 32);
    f.p_tx__half.set<bool>(x & 64);
    f.p_tx__act.set<bool>(x & 128);
    f.p_rx__mid.set<bool>(x & 256);
    f.p_rx__end.set<bool>(x & 512);
    f.p_crc__msb.set<bool>(x & 1024);
    f.p_rx__hunt.set<bool>(x & 2048);
    f.p_rx__last.set<bool>(x & 4096);
    f.p_tag.set<unsigned>(x >> 13);
    f.step();
    unsigned y = f.p_line.get<unsigned>() | (f.p_rx__bit.get<unsigned>() << 4)
        | (f.p_rx__valid.get<unsigned>() << 5) | (f.p_tx__stall.get<unsigned>() << 6)
        | (f.p_restart.get<unsigned>() << 7) | (f.p_ev.get<unsigned>() << 8)
        | (f.p_crc__bit.get<unsigned>() << 10) | (f.p_crc__valid.get<unsigned>() << 11)
        | (f.p_rx__cut.get<unsigned>() << 12);
#if STATE_BITS
    if (enabled) state = f.p_stateOut;
#endif
    return y;
}
}
