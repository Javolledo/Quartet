// Runs one thread on the reference model and measures D = TIME - deadline at the first look of every instruction.
// It reads commands from the standard input, all in decimal, and answers each with one line:
//
//   P n word...                             program of the thread, at the start of its page
//   W n (pc what)...                        ages to measure at the end of an instruction: what = flag 0 to 9 (MAIL0 MAIL1,
//                                           LU.TXE RXF EV0 EV1), or 100 + the address of a label
//   R seed runs clocks  n (flag period)...  n (word low high)...  n (pin level clocks)...
//       random inputs, neighbours and host: flags at least `period` apart, limits of the words of the page, and the longest
//       time that a pin keeps a level. Answer: errors, then `pc low high` for D and `w index high` for the ages
//   S r0..r7 D  n (pc kind hold value age*6)...   target again
//       the inputs of an example, in order: 0 load, 1 wait, 2 in. Answer: errors, D and the ages when the thread comes to
//       `target`, after the last input and `again` more visits
#include "../model/model.hpp"
#include <cstdio>
#include <iostream>
#include <map>
#include <random>
#include <vector>
using namespace quartet;

namespace {
constexpr int STALE = 1 << 30;
struct Entry { unsigned pc; int kind, hold, value, ages[6]; };
struct Limit { int a, b, c; };
struct Measure { unsigned pc; int what; };
std::vector<W> program;
std::vector<Measure> measures;

bool waits(W ins) {
    unsigned op = ins >> 12;
    return (op == 9 && !(ins & 0x20)) || (op == 10 && !(ins & 0x180)) || (op == 15 && !(ins & 0x400));
}

struct Bench {
    Model m{1};
    unsigned thread;
    std::mt19937 rng;
    bool holding = false;
    std::map<unsigned, std::pair<int, int>> seen;
    std::map<int, int> ages;
    int raised[6], base[6];                 // first raise that nobody has looked at, and the one found last
    std::map<unsigned, int> passed;         // label -> clock
    int last = 0;

    Bench(unsigned t, unsigned seed) : thread(t), rng(seed) {
        for (int i = 0; i < 6; i++) { raised[i] = -1; base[i] = -(1 << 20); }
    }
    Cluster &c() { return m.c[0]; }
    Thread &me() { return c().t[thread]; }
    unsigned any(unsigned n) { return rng() % n; }
    unsigned flag_bit(int f) { return f < 2 ? 2 * thread + f : 8 + 4 * (thread / 2) + f - 2; }

    void load() {
        for (size_t i = 0; i < program.size(); i++) c().prog[thread * 256 + i] = program[i];
    }
    bool mine() { return (m.time & 3) == thread && c().fetched[0].valid && (c().run >> thread & 1); }
    int behind() {
        W age = W(m.time - me().deadline);
        return me().stale || (age >= 0x7ffc && age < 0x8000) ? STALE : int(int16_t(age));
    }
    unsigned pc() { return (me().pc - thread * 256) & 1023; }
    // In the clock c, after its step: visible from c + 1, like every raise of the chip.
    void raise(int f) {
        unsigned bit = flag_bit(f);
        if (!(c().flags >> bit & 1)) raised[f] = int(m.time) - 1;
        c().flags |= 1 << bit;
        if (f == 4) c().lu[thread / 2].cap = W(m.time - 1);
    }
    void step(q_input in) {
        bool own = mine();
        unsigned at = pc();
        W ins = c().fetched[0].word;
        int now = int(m.time);
        W before = c().flags;
        if (own && !holding) {
            last = behind();
            auto it = seen.emplace(at, std::make_pair(last, last)).first;
            it->second.first = std::min(it->second.first, last);
            it->second.second = std::max(it->second.second, last);
        }
        m.step(in);
        if (!own) return;
        holding = waits(ins) && pc() == at;
        if (holding) return;
        if (ins >> 12 == 15)
            for (int f = 0; f < 6; f++) {
                bool asked = f < 2 ? !(ins & 0x200) && (ins >> f & 1) : (ins & 0x200) && (ins >> (f - 2) & 1);
                if (asked && (before >> flag_bit(f) & 1)) { base[f] = raised[f]; raised[f] = -1; }
            }
        for (size_t i = 0; i < measures.size(); i++) {
            if (measures[i].pc != at) continue;
            int what = measures[i].what;
            int age = now - (what < 100 ? base[what] : passed.count(what - 100) ? passed[what - 100] : -(1 << 20));
            auto it = ages.emplace(int(i), age).first;
            it->second = std::max(it->second, age);
        }
        passed[at] = now;
    }
    unsigned errors() { return c().err >> (4 * thread) & 15; }
};

void answer(unsigned errors, std::map<unsigned, std::pair<int, int>> &seen, std::map<int, int> &ages) {
    std::printf("%u", errors);
    for (auto &s : seen) std::printf(" %u %d %d", s.first, s.second.first, s.second.second);
    for (auto &a : ages) std::printf(" w %d %d", a.first, a.second);
    std::printf("\n");
}

void random_runs(unsigned seed, int runs, int clocks, const std::vector<Limit> &periods, const std::vector<Limit> &words,
                 const std::vector<Limit> &pins) {
    std::map<unsigned, std::pair<int, int>> seen;
    std::map<int, int> ages;
    unsigned errors = 0;
    for (int run = 0; run < runs; run++) {
        unsigned thread = run & 3;
        Bench b(thread, seed + 7919 * run);
        auto &c = b.c();
        // The neighbours run random programs, in a group of their own.
        W prog[1024], data[1024];
        q_generate(seed + run, 0, prog, data);
        for (int i = 0; i < 1024; i++) { c.prog[i] = prog[i]; c.data[i] = W(b.rng()); }
        b.load();
        for (auto &w : words) c.data[thread * 256 + w.a] = W(b.any(3) ? w.b + b.any(w.c - w.b + 1) : w.b);
        c.group = 0;
        bool free_mail = true;
        for (auto &p : periods) if (p.a < 2) free_mail = false;
        for (unsigned i = 0; i < 4; i++) if (i != thread) c.group |= 1 << (2 * i);
        c.group |= 1 << (2 * (5 - thread / 2)) | (free_mail ? 1 << (12 + thread) : 0);
        for (unsigned i = 0; i < 8; i++) if (i / 2 != thread) c.memgrp |= 1 << (2 * i);
        for (int i = 0; i < 8; i++) b.me().r[i] = W(b.rng());
        b.me().deadline = W(b.rng());
        for (unsigned n = b.any(200); n; n--) b.m.step({});
        c.run = b.any(4) ? 15 : 1 << thread;
        unsigned pins_now = b.rng() & 0x1FFF;
        int pin_next[13], flag_next[6], scale = 4 << b.any(8);
        for (int &n : pin_next) n = int(b.m.time) + b.any(scale);
        for (auto &l : pins) pin_next[l.a] = int(b.m.time) + b.any(4);
        for (int &n : flag_next) n = int(b.m.time) + b.any(scale);
        for (int n = 0; n < clocks; n++) {
            q_input in{};
            for (int p = 0; p < 13; p++) {
                if (int(b.m.time) < pin_next[p]) continue;
                pins_now ^= 1u << p;
                int level = pins_now >> p & 1, longest = 1 << 20;
                int shortest = 4;
                for (auto &l : pins) {
                    if (l.a != p) continue;
                    shortest = 8;               // a loop of two instructions has to see it
                    if (l.b == level) longest = l.c;
                }
                int time = shortest + b.any(b.any(4) ? 40 : 40 * scale);
                pin_next[p] = int(b.m.time) + (longest < time || (longest < 1 << 20 && b.any(2)) ? longest : time);
            }
            in.pins = W(pins_now);
            if (b.any(2)) { in.valid = 1; in.address = W(b.rng() & 0x7FF); }
            b.step(in);
            for (int f = 0; f < 6; f++) {
                if (int(b.m.time) - 1 < flag_next[f]) continue;
                int period = 1 + b.any(20 * scale);
                for (auto &p : periods) if (p.a == f) period = p.b + (b.any(4) ? 0 : b.any(2 * p.b));
                b.raise(f);
                flag_next[f] = int(b.m.time) - 1 + period;
            }
        }
        errors |= b.errors();
        for (auto &s : b.seen) {
            auto it = seen.emplace(s.first, s.second).first;
            it->second.first = std::min(it->second.first, s.second.first);
            it->second.second = std::max(it->second.second, s.second.second);
        }
        for (auto &a : b.ages) {
            auto it = ages.emplace(a.first, a.second).first;
            it->second = std::max(it->second, a.second);
        }
    }
    answer(errors, seen, ages);
}

void replay(const int *r, int d, const std::vector<Entry> &entries, unsigned target, int again) {
    Bench b(0, 1);
    b.load();
    b.c().run = 1;
    while (!b.mine()) b.m.step({});
    for (int i = 0; i < 8; i++) b.me().r[i] = W(r[i]);
    b.me().deadline = W(b.m.time - d);
    size_t next = 0;
    int held = 0;
    for (long n = 0; n < 20000000; n++) {
        q_input in{};
        if (b.mine()) {
            unsigned pc = b.pc();
            if (next == entries.size() && pc == target && !b.holding && !again--) {
                int value = b.behind();
                b.ages.clear();                 // only this visit
                b.step(in);
                std::printf("%u %d", b.errors(), value);
                for (auto &a : b.ages) if (measures[a.first].pc == target) std::printf(" w %d %d", a.first, a.second);
                std::printf("\n");
                return;
            }
            if (next < entries.size() && entries[next].pc == pc) {
                const Entry &e = entries[next];
                W ins = b.c().fetched[0].word;
                if (!b.holding) held = 0;
                bool ends = held >= e.hold;
                if (e.kind == 0) {
                    unsigned s = ins >> 6 & 7, imm = ins & 63;
                    unsigned at = s < 6 ? (b.me().r[s] + imm) & 4095 : imm;
                    if (s != 7 && at < 1024) b.c().data[at] = W(e.value);
                    else if (s == 7 && imm == 6) b.c().lu[0].cap = W(b.m.time + e.value);
                } else if (e.kind == 2) {
                    unsigned p = ins >> 8 & 15, wide = ins >> 4 & 1;
                    in.pins = W(wide ? e.value << (p & 12) : e.value << p);
                } else if (ins >> 12 == 9) {
                    bool met = ends && e.value;
                    if (met == bool(ins & 0x80)) in.pins = 0xFFFF;
                } else if (ends && e.value) {
                    unsigned mask = ins & e.value;
                    b.c().flags |= ins & 0x200 ? mask << 8 : mask & 3;
                    for (int f = 0; f < 6; f++) b.raised[f] = int(b.m.time) - e.ages[f];
                }
                held += 4;
                if (ends) next++;
            }
        }
        b.step(in);
    }
    std::printf("0 none\n");
}

std::vector<Limit> limits(int fields) {
    int n;
    std::cin >> n;
    std::vector<Limit> out(n);
    for (auto &l : out) {
        std::cin >> l.a >> l.b;
        l.c = 0;
        if (fields == 3) std::cin >> l.c;
    }
    return out;
}
}

int main() {
    char command;
    while (std::cin >> command) {
        int n;
        if (command == 'P') {
            std::cin >> n;
            program.resize(n);
            for (auto &w : program) { unsigned x; std::cin >> x; w = W(x); }
        } else if (command == 'W') {
            std::cin >> n;
            measures.resize(n);
            for (auto &w : measures) std::cin >> w.pc >> w.what;
        } else if (command == 'R') {
            unsigned seed;
            int runs, clocks;
            std::cin >> seed >> runs >> clocks;
            auto periods = limits(2), words = limits(3), pins = limits(3);
            random_runs(seed, runs, clocks, periods, words, pins);
            std::fflush(stdout);
        } else if (command == 'S') {
            int r[8], d;
            unsigned target;
            for (int &x : r) std::cin >> x;
            std::cin >> d >> n;
            std::vector<Entry> entries(n);
            for (auto &e : entries) {
                std::cin >> e.pc >> e.kind >> e.hold >> e.value;
                for (int &age : e.ages) std::cin >> age;
            }
            int again;
            std::cin >> target >> again;
            replay(r, d, entries, target, again);
            std::fflush(stdout);
        }
    }
}
