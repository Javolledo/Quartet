#pragma once
#include "quartet.h"
namespace quartet {
// Test fixtures. Encoding follows quartet_pkg, independent of LUT layout.
struct Probe {
    uint16_t drive{}, cfg0{}; uint32_t inputs{};
    unsigned ticks{};
    bool enabled{};
    static uint16_t tick(void *ctx,uint32_t in,uint8_t en,const uint16_t *cfg,uint8_t reset) {
        auto &p=*static_cast<Probe *>(ctx);
        if (reset) { p={}; return 0; }
        p.inputs=in; p.enabled=en; p.cfg0=cfg[0]; ++p.ticks;
        return p.drive;
    }
};
// pin0 feeds RX and CRC on pin1. pin2 restarts, pin3 stalls. TX on line0.
inline uint16_t serial(void *,uint32_t in,uint8_t en,const uint16_t *,uint8_t) {
    if (!en) return 0;
    return ((in>>4)&1) | ((in&3)<<4) | ((in&3)<<10) | ((in&4)<<5) | ((in&8)<<3);
}
// A registered copy of pins on the lines, plus rising pin0 on EV0.
struct Delay {
    uint16_t last{};
    static uint16_t tick(void *ctx,uint32_t x,uint8_t en,const uint16_t *,uint8_t reset) {
        auto &d=*static_cast<Delay *>(ctx);
        if (reset || !en) { d.last=0; return 0; }
        uint16_t y=d.last|((x&~d.last&1)<<8);
        d.last=x&15;
        return y;
    }
};
}
