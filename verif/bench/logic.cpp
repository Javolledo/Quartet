// The eFPGA as in the chip: the 39 words that the board loads decide what it does.
#include "../lockstep/fabric.h"
#include <new>
extern "C" {
void *create() { return new Logic; }
void *clone_state(const void *src) { return new (std::nothrow) Logic(*static_cast<const Logic *>(src)); }
void copy_state(void *dst, const void *src) { *static_cast<Logic *>(dst) = *static_cast<const Logic *>(src); }
void drop(void *ctx) { delete static_cast<Logic *>(ctx); }
uint16_t tick(void *ctx, uint32_t inputs, uint8_t enable, const uint16_t *cfg, uint8_t reset) {
    return Logic::tick(ctx, inputs, enable, cfg, reset);
}
}
