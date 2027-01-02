// Compares two copies of the reference model running the same thread: one starts with no old flags,
// the other starts with a chosen set of old flags. Both get the exact same inputs and later events.
//
// Commands on stdin (decimal):
//   P n word...                                 program words, loaded at the start of the thread page
//   R thread seed clocks old_mask partner_mode  run one comparison; prints OK or DIFF clk pc what a b
#include "../model/model.hpp"
#include <cstdio>
#include <cstring>
#include <iostream>
#include <random>
#include <vector>
using namespace quartet;

namespace {
std::vector<W> program;

bool bit(U x, unsigned n) { return (x >> n) & 1; }

struct Reads {
    unsigned regs;
    bool z, n;
};

Reads instruction_reads(W ins) {
    unsigned op = ins >> 12, d = (ins >> 9) & 7, s = (ins >> 6) & 7, k = ins & 15;
    Reads out{0, false, false};
    switch (op) {
    case 1: if (bit(ins, 8)) out.regs |= 1u << d; break;                    // ldih keeps low byte
    case 2: out.regs |= 1u << d; break;
    case 3:
        if (k <= 4 || k == 13) out.regs |= (1u << d) | (1u << s);
        else if (k != 11 && k != 12) out.regs |= 1u << s;
        break;
    case 4:
        if (d == 7) out.regs |= 1u << s;
        else if (d == 1 || d == 2) out.z = true;
        else if (d == 3 || d == 4) out.n = true;
        break;
    case 5: out.regs |= 1u << d; break;
    case 6: out.regs |= 1u << 6; break;
    case 7: out.regs |= 1u << 7; break;                                    // in shifts into r7
    case 10: if (((ins >> 7) & 3) != 3) out.regs |= 1u << d; break;
    case 11: if (s < 6) out.regs |= 1u << s; break;
    case 12:
        out.regs |= 1u << d;
        if (s < 6) out.regs |= 1u << s;
        break;
    case 13: out.regs |= 1u << d; break;
    default: break;
    }
    return out;
}

unsigned flag_bit(unsigned thread, int f) {
    if (f < 2) return 2 * thread + f;
    unsigned unit = f < 6 ? thread / 2 : 1 - thread / 2;
    return 8 + 4 * unit + (f - 2) % 4;
}

void setup_model(Model &m, unsigned thread, const W regs[8], W deadline, bool z, bool n, bool stale,
                 const W data[1024], W initial_flags, W pins_now, bool partner) {
    auto &c = m.c[0];
    for (int i = 0; i < 1024; i++) c.data[i] = data[i];
    for (size_t i = 0; i < program.size(); i++) c.prog[thread * 256 + i] = program[i];
    auto &t = c.t[thread];
    t.pc = W(thread * 256);
    for (int i = 0; i < 8; i++) t.r[i] = regs[i];
    t.deadline = deadline;
    t.z = z;
    t.n = n;
    t.stale = stale;
    c.flags = initial_flags;
    c.run = W(1u << thread);
    if (partner) {
        unsigned p = thread ^ 1;
        // Partner signals PAIR0/PAIR1 periodically without reading shared memory.
        W base = W(p * 256);
        c.prog[base + 0] = 0x0000;                                         // nop
        c.prog[base + 1] = 0x0104;                                         // signal PAIR0
        c.prog[base + 2] = 0x0000;                                         // nop
        c.prog[base + 3] = 0x0108;                                         // signal PAIR1
        c.prog[base + 4] = 0x41fc;                                         // jmp -4 (back to base + 0)
        c.t[p].pc = base;
        c.run |= W(1u << p);
    }
    // Prefetch so the thread starts cleanly at the same clock in both copies.
    (void)pins_now;
}

bool lu_state_diff(const Unit &a, const Unit &b) {
    return a.txc != b.txc || a.ctrl != b.ctrl || a.div != b.div || a.sync != b.sync ||
           a.psel != b.psel || a.mid != b.mid || a.poly != b.poly || a.seed != b.seed ||
           a.tbuf != b.tbuf || a.tctl != b.tctl || a.tfull != b.tfull ||
           a.pipe[2].valid != b.pipe[2].valid || a.pipe[2].index != b.pipe[2].index ||
           a.pipe[2].data != b.pipe[2].data;
}

bool action_diff(const Action &a, const Action &b) {
    return a.valid != b.valid || (a.valid && (a.pin != b.pin || a.level != b.level || a.enable != b.enable));
}

void report(int clk, unsigned pc, const char *what, unsigned va, unsigned vb) {
    std::printf("DIFF %d %u %s %u %u\n", clk, pc, what, va, vb);
}

void compare(unsigned thread, unsigned seed, int clocks, unsigned old_mask, int partner_mode) {
    std::mt19937 rng(seed);
    W regs[8], data[1024];
    for (auto &r : regs) r = W(rng());
    for (auto &d : data) d = W(rng());
    W deadline = W(rng() & 3 ? (rng() % 96) : rng());
    bool z0 = rng() & 1, n0 = rng() & 1, stale0 = (rng() & 15) == 0;
    W pins_now = W(rng() & 0x1FFF);
    int scale = 4 + int(rng() % 60);
    int pin_next[13], flag_next[10];
    for (int &x : pin_next) x = int(rng() % (scale * 2));
    bool quiet = (rng() & 7) == 0;
    for (int &x : flag_next) x = quiet ? clocks + 100 : int(rng() % (scale * 3));
    int mail_host_next = quiet ? clocks + 100 : int(rng() % (scale * 2));

    Model a(1), b(1);
    setup_model(a, thread, regs, deadline, z0, n0, stale0, data, 0, pins_now, partner_mode != 0);
    setup_model(b, thread, regs, deadline, z0, n0, stale0, data, W(old_mask), pins_now, partner_mode != 0);

    bool r_dirty[8]{}, z_dirty = false, n_dirty = false;
    unsigned other_flags_mask = ~(3u << (2 * thread)) & 0xFFu;
    int first_exec_delay = 2 + int(rng() % 4);
    (void)first_exec_delay;

    for (int clk = 0; clk < clocks; clk++) {
        for (int p = 0; p < 13; p++) {
            if (clk < pin_next[p]) continue;
            pins_now ^= W(1u << p);
            pin_next[p] = clk + 1 + int(rng() % (scale * 2));
        }
        q_input in{};
        in.pins = pins_now;
        if (clk >= mail_host_next) {
            unsigned mask = (1u + (rng() % 3)) << (2 * thread);
            in.valid = 1;
            in.cluster = 0;
            in.write = 1;
            in.address = 0x605;
            in.data = W(mask);
            mail_host_next = clk + 1 + int(rng() % (scale * 3));
        }

        auto &ca = a.c[0];
        auto &cb = b.c[0];
        auto &ta = ca.t[thread];
        auto &tb = cb.t[thread];
        bool active = (a.time & 3) == thread && ca.fetched[0].valid && bit(ca.run, thread);
        W ins = ca.fetched[0].word;
        unsigned pc_before = (ta.pc - thread * 256) & 1023;
        bool is_teste = active && (ins >> 12) == 15 && bit(ins, 10);
        bool is_teste_get = is_teste && bit(ins, 11);
        bool is_ld = active && (ins >> 12) == 11;
        unsigned ld_d = (ins >> 9) & 7;
        bool is_sys_flags_ld = false;
        if (is_ld) {
            unsigned s = (ins >> 6) & 7, imm6 = ins & 63;
            unsigned addr = s < 6 ? ((ta.r[s] + imm6) & 0xFFFu)
                          : s == 6 ? ((thread * 256u + imm6) & 0xFFFu)
                          : ((imm6 >> 4) == 2 ? (0x600u + (imm6 & 15u)) : 0u);
            is_sys_flags_ld = (addr == 0x604u);
        }

        if (active) {
            Reads rd = instruction_reads(ins);
            for (int i = 0; i < 8; i++) {
                if ((rd.regs >> i & 1) && r_dirty[i]) {
                    char name[4] = {'r', char('0' + i), 0, 0};
                    report(clk, pc_before, name, ta.r[i], tb.r[i]);
                    return;
                }
            }
            if (rd.z && z_dirty) {
                report(clk, pc_before, "z", ta.z, tb.z);
                return;
            }
            if (rd.n && n_dirty) {
                report(clk, pc_before, "n", ta.n, tb.n);
                return;
            }
        }

        a.step(in);
        b.step(in);

        if (ta.pc != tb.pc) {
            report(clk, pc_before, "pc", (ta.pc - thread * 256) & 1023, (tb.pc - thread * 256) & 1023);
            return;
        }
        if (ta.deadline != tb.deadline) { report(clk, pc_before, "deadline", ta.deadline, tb.deadline); return; }
        if (ta.stale != tb.stale) { report(clk, pc_before, "stale", ta.stale, tb.stale); return; }
        if (action_diff(ta.pending, tb.pending)) { report(clk, pc_before, "pending", ta.pending.valid, tb.pending.valid); return; }
        if (a.level != b.level || a.enable != b.enable) { report(clk, pc_before, "pin", a.level, b.level); return; }
        if (std::memcmp(ca.data.data(), cb.data.data(), sizeof(ca.data)) != 0) {
            for (int i = 0; i < 1024; i++) {
                if (ca.data[i] != cb.data[i]) { report(clk, pc_before, "mem", ca.data[i], cb.data[i]); return; }
            }
        }
        if (lu_state_diff(ca.lu[0], cb.lu[0]) || lu_state_diff(ca.lu[1], cb.lu[1])) {
            report(clk, pc_before, "lu", ca.lu[0].tbuf, cb.lu[0].tbuf);
            return;
        }
        if (ca.hev != cb.hev) { report(clk, pc_before, "hev", ca.hev, cb.hev); return; }
        unsigned ea = (ca.err >> (4 * thread)) & 15, eb = (cb.err >> (4 * thread)) & 15;
        if (ea != eb) { report(clk, pc_before, "err", ea, eb); return; }
        if ((ca.flags & other_flags_mask) != (cb.flags & other_flags_mask)) {
            report(clk, pc_before, "signal", ca.flags & other_flags_mask, cb.flags & other_flags_mask);
            return;
        }

        // Only a teste or a SYS.FLAGS read may create a difference in z, n, or destination reg.
        for (int i = 0; i < 8; i++) {
            bool eq = ta.r[i] == tb.r[i];
            if (!eq && !r_dirty[i]) {
                if ((is_teste_get && i == 7) || (is_sys_flags_ld && i == int(ld_d))) {
                    r_dirty[i] = true;
                } else {
                    char name[4] = {'r', char('0' + i), 0, 0};
                    report(clk, pc_before, name, ta.r[i], tb.r[i]);
                    return;
                }
            } else if (eq) {
                r_dirty[i] = false;
            }
        }
        if (ta.z != tb.z && !z_dirty) {
            if (is_teste) z_dirty = true;
            else { report(clk, pc_before, "z", ta.z, tb.z); return; }
        } else if (ta.z == tb.z) {
            z_dirty = false;
        }
        if (ta.n != tb.n && !n_dirty) {
            if (is_teste) n_dirty = true;
            else { report(clk, pc_before, "n", ta.n, tb.n); return; }
        } else if (ta.n == tb.n) {
            n_dirty = false;
        }

        W raise = 0;
        for (int f = 0; f < 10; f++) {
            if (clk < flag_next[f]) continue;
            raise |= W(1u << flag_bit(thread, f));
            flag_next[f] = clk + 1 + int(rng() % (scale * 4));
        }
        if (raise) {
            ca.flags |= raise;
            cb.flags |= raise;
        }
    }
    std::printf("OK\n");
}
} // namespace

int main() {
    char cmd;
    while (std::cin >> cmd) {
        if (cmd == 'P') {
            int n;
            std::cin >> n;
            program.resize(n);
            for (auto &w : program) {
                unsigned x;
                std::cin >> x;
                w = W(x);
            }
        } else if (cmd == 'R') {
            unsigned thread, seed, old_mask;
            int clocks, partner_mode;
            std::cin >> thread >> seed >> clocks >> old_mask >> partner_mode;
            compare(thread, seed, clocks, old_mask, partner_mode);
            std::fflush(stdout);
        }
    }
}
