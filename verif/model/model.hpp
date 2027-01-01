#pragma once
#include "quartet.h"
#include <array>

namespace quartet {
using W = uint16_t;
using U = uint32_t;
using B = uint8_t;
using Memory = std::array<W,1024>;
struct Action {
    bool valid{};
    B pin{};
    bool level{}, enable{};
};
struct Thread {
    W pc{}, r[8]{}, deadline{};
    bool z{}, n{}, stale{};
    Action pending{};
};
struct ConfigWrite { bool valid{}; B index{}; W data{}; };
struct Unit {
    W txc{}, ctrl{}, div{}, sync{}, psel{}, mid{}, cap{};
    U poly{}, seed{}, crc{};
    W tsh{}, tbuf{}, tctl{}, tc{}, rsh{}, rxd{}, rc{};
    bool tfull{}, tact{}, hunt{}, ron{}, rfull{}, tmore{}, cfg_busy{}, cfg_unsafe{};
    B tpos{}, rlen{}, rnb{}, tcnt{}, tag{}, rcnt{}, ev{}, line_late{};
    W cfg[192]{};
    ConfigWrite pipe[3]{};
};
struct Fetch { bool valid{}; W word{}; };
struct Cluster {
    Thread t[4]{};
    Unit lu[2]{};
    W run{}, group{}, memgrp{}, irqen{}, flags{}, hev{}, err{}, err2{};
    Memory prog{}, data{};
    Fetch fetched[2]{};
};
struct Fabric { q_fabric tick{}; void *ctx{}; };
struct Model {
    const unsigned clusters, luts, cfg_words;
    Cluster c[2]{};
    U time{};
    W high[4]{}, pin[14]{}, level{}, enable{}, sum{}, herr{};
    W pads() const;                     // levels on the wires to the pads
    bool irq{};
    Fabric fabric[2][2]{};
    explicit Model(unsigned clusters=1, unsigned luts=16, unsigned cfg_words=39);
    void reset();
    void attach(unsigned cluster, unsigned unit, q_fabric tick, void *ctx=nullptr);
    q_output step(q_input input={});
};
} // namespace quartet
