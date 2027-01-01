// SPDX-License-Identifier: Apache-2.0
// What is between the page and the model of the chip (verif/model): the wires, the two flip-flops of every input, the
// SPI port of the host and a recording of all of it. The chip itself is only called, through quartet.h.
//
// The same file is compiled for the browser. The native side of the test does not use it: see tests/native.py.
#include "../verif/lockstep/fabric.h"
#include "../verif/model/quartet.h"
#include <cstdio>
#include <cstdlib>
#include <vector>

namespace {
constexpr unsigned WIRES = 19, SENSED = 13, DEVICES = 4;    // wires: uio0-7, ui3-7, uo0 uo1 uo4-7
constexpr unsigned CLUSTERS = 2, LUTS = 16, CFG_WORDS = 39;
constexpr uint32_t CLOCK_PS = 50000, CLOCK_DIV = 3;                      // a period of 60 MHz: 50000/3 ps
constexpr size_t VIEW_MAX = 1u << 21;

struct Wave { uint32_t clock, wires; };
struct Sense { uint32_t clock, pins; };                 // the inputs, before the flip-flops, from this clock on
struct Output { uint32_t clock, pins; };                // level | enable << 16, after this clock
struct Request { uint32_t clock, command, data, load; };
struct Word { uint64_t ps; uint16_t command, data; };

void *clone(const void *p) { return new Logic(*static_cast<const Logic *>(p)); }
void copy(void *to, const void *from) { *static_cast<Logic *>(to) = *static_cast<const Logic *>(from); }
void drop(void *p) { delete static_cast<Logic *>(p); }

struct Chip {
    q_model *model{};
    Logic logic[CLUSTERS][2];
    uint32_t clock{};
    uint16_t raw{}, first{}, second{};
    q_input request{};
    q_output out{};
    uint32_t dev_out[DEVICES]{}, dev_on[DEVICES]{}, pull = (1u << WIRES) - 1;
    uint32_t wires{}, fights{};
    std::vector<Wave> view;

    std::vector<Word> words;                            // what the host still has to send, and when each word is due
    size_t word{};
    uint32_t lost{};                                    // words that came while the one before still waited
    bool loading{};
    std::vector<uint16_t> answers;

    q_snapshot *mark{};                                 // the recording starts here
    uint32_t mark_clock{}, mark_limit{};
    uint16_t mark_first{}, mark_second{};
    q_output mark_out{};
    std::vector<Sense> senses;
    std::vector<Output> outputs;
    std::vector<Request> requests;
};
Chip chip;

uint32_t resolve() {
    uint32_t low = 0, high = 0;
    for (unsigned d = 0; d < DEVICES; d++) {
        low |= chip.dev_on[d] & ~chip.dev_out[d];
        high |= chip.dev_on[d] & chip.dev_out[d];
    }
    // The drivers of the chip: uio0-7 are wires 0-7 with an enable, the six uo are wires 13-18 and always on.
    uint32_t level = (chip.out.level & 0xff) | (uint32_t(chip.out.level) >> 8 & 0x3f) << SENSED;
    uint32_t on = (chip.out.enable & 0xff) | 0x3fu << SENSED;
    low |= on & ~level;
    high |= on & level;
    chip.fights |= low & high;
    return (high | (chip.pull & ~low)) & ~(low & high) & ((1u << WIRES) - 1);
}
void log_wires(uint32_t now) {
    if (now == chip.wires) return;
    chip.wires = now;
    if (!chip.view.empty() && chip.view.back().clock == chip.clock) chip.view.back().wires = now;
    else if (chip.view.size() < VIEW_MAX) chip.view.push_back({chip.clock, now});
}
bool recording() { return chip.mark && chip.clock - chip.mark_clock < chip.mark_limit; }
uint16_t sensed() { return chip.wires & ((1u << SENSED) - 1); }
uint32_t packed(const q_output &o) { return o.level | uint32_t(o.enable) << 16; }

void sense() {
    if (sensed() == chip.raw) return;
    chip.raw = sensed();
    if (!recording()) return;
    if (!chip.senses.empty() && chip.senses.back().clock == chip.clock) chip.senses.back().pins = chip.raw;
    else chip.senses.push_back({chip.clock, chip.raw});
}
void tick() {
    const bool record = recording();
    const auto before = packed(chip.out);
    const auto due = [](const Word &w) { return w.ps * CLOCK_DIV < uint64_t(chip.clock + 1) * CLOCK_PS; };
    if (chip.request.valid && chip.word + 1 < chip.words.size() && due(chip.words[chip.word + 1])) ++chip.lost;
    if (!chip.request.valid && chip.word < chip.words.size()) {
        auto &w = chip.words[chip.word];
        if (due(w)) {
            // `dropped`, the last field, stays 0: the host port of the page cannot lose a word. A word takes 120 clocks at
            // 8 MHz. It waits for a clock without ld or st, or for the program memory of a thread that is halted, and every
            // cluster of the page has two threads that never run: one clock in four is free, whatever the programs do.
            // `lost` counts the words for which this was not true, and the test wants 0.
            chip.request = {0, uint16_t(w.command & 4095), w.data, 1, uint8_t(w.command >> 15),
                            uint8_t(w.command >> 12 & 7), 0};
            if (record) chip.requests.push_back({chip.clock, w.command, w.data, chip.loading});
        }
    }
    chip.request.pins = chip.second;
    q_step(chip.model, &chip.request, &chip.out);
    chip.second = chip.first;
    chip.first = chip.raw;
    ++chip.clock;
    if (chip.out.grant) {
        chip.answers.push_back(chip.out.data);
        chip.request.valid = 0;
        ++chip.word;
    }
    if (record && packed(chip.out) != before) chip.outputs.push_back({chip.clock, packed(chip.out)});
}
} // namespace

extern "C" {
// Power-up: random memories, and the recording starts.
void chip_reset(uint32_t seed, uint32_t record_clocks) {
    q_snapshot_destroy(chip.mark);
    if (chip.model) q_destroy(chip.model);
    chip = Chip{};
    chip.model = q_create(CLUSTERS, LUTS, CFG_WORDS);
    q_scramble(chip.model, seed);
    for (unsigned c = 0; c < CLUSTERS; c++)
        for (unsigned u = 0; u < 2; u++)
            q_attach_stateful(chip.model, c, u, Logic::tick, &chip.logic[c][u], {clone, copy, drop});
    chip.wires = resolve();
    chip.raw = chip.first = chip.second = sensed();
    chip.view.push_back({0, chip.wires});
    chip.mark = q_save(chip.model);
    chip.mark_limit = record_clocks;
    chip.mark_first = chip.first;
    chip.mark_second = chip.second;
    chip.senses.push_back({0, chip.raw});
}
void chip_pulls(uint32_t mask) { chip.pull = mask; log_wires(resolve()); sense(); }
// A device lets a wire go (on = 0) or drives it. Returns the levels of all wires.
uint32_t chip_drive(unsigned device, unsigned wire, unsigned out, unsigned on) {
    const uint32_t bit = 1u << wire;
    chip.dev_out[device] = (chip.dev_out[device] & ~bit) | (out ? bit : 0);
    chip.dev_on[device] = (chip.dev_on[device] & ~bit) | (on ? bit : 0);
    log_wires(resolve());
    sense();
    return chip.wires;
}
// Runs to a clock, or until one of these wires moves. Returns the levels of all wires.
uint32_t chip_run(uint32_t until, uint32_t watch) {
    const uint32_t before = chip.wires;
    while (chip.clock < until) {
        const auto pins = packed(chip.out);
        tick();
        if (packed(chip.out) == pins) continue;
        log_wires(resolve());
        sense();
        if ((chip.wires ^ before) & watch) break;
    }
    return chip.wires;
}
uint32_t chip_clock() { return chip.clock; }
uint32_t chip_fights() { return chip.fights; }
uint32_t chip_lost() { return chip.lost; }

// One command of the host (spec, section 12), as verif/bench/model.py: a write is asked for when its last bit has
// arrived, and a read when the word before it starts. ps: when the select falls. half: half a period of its clock.
void chip_host(const uint16_t *frame, unsigned count, double ps, uint32_t half, unsigned loading) {
    const uint16_t command = frame[0], write = command & 0x8000;
    if (chip.word < chip.words.size()) ++chip.lost;
    chip.words.clear();
    chip.answers.clear();
    chip.word = 0;
    chip.loading = loading;
    for (unsigned i = 0; i + 1 < count; i++)
        chip.words.push_back({uint64_t(ps) + uint64_t(32 * half) * (i + (write ? 2 : 1)),
                              uint16_t((command & 0xf000) | ((command + i) & 4095)), frame[i + 1]});
}
unsigned chip_answers() { return chip.answers.size(); }
const uint16_t *chip_answer_data() { return chip.answers.data(); }

const Wave *chip_view() { return chip.view.data(); }
unsigned chip_view_size() { return chip.view.size(); }
void chip_view_clear() { chip.view.clear(); }
uint32_t chip_read(const char *path) {
    uint32_t value = 0;
    return q_read(chip.model, path, &value) ? value : 0xffffffff;
}

// From now on, everything that goes in and comes out is kept, for so many clocks.
void chip_mark(uint32_t clocks) {
    q_snapshot_destroy(chip.mark);
    chip.mark = q_save(chip.model);
    chip.mark_clock = chip.clock;
    chip.mark_limit = clocks;
    chip.mark_first = chip.first;
    chip.mark_second = chip.second;
    chip.mark_out = chip.out;
    chip.senses.clear();
    chip.outputs.clear();
    chip.requests.clear();
    chip.senses.push_back({chip.clock, chip.raw});
}
const void *chip_record(unsigned what) {
    return what == 0 ? (const void *)chip.senses.data() : what == 1 ? (const void *)chip.outputs.data()
                                                                    : (const void *)chip.requests.data();
}
unsigned chip_record_size(unsigned what) {
    return what == 0 ? chip.senses.size() : what == 1 ? chip.outputs.size() : chip.requests.size();
}
// The proof of the page that the others did not notice. A second chip starts from the mark, gets the same inputs and the
// same words of the host except those of the load, and its pins are compared in every clock. pins: those that stay.
// If its outputs are the same, the devices would have answered the same, so nothing was left out.
// spoil: one input bit is wrong in the second run, and then the comparison has to fail.
struct Verdict { uint32_t clocks, edges, different, first; };
Verdict verdict;
const Verdict *chip_compare(uint32_t pins, unsigned spoil) {
    verdict = {};
    auto *now = q_save(chip.model);
    q_restore(chip.model, chip.mark);
    uint16_t raw = chip.senses[0].pins, one = chip.mark_first, two = chip.mark_second;
    q_output out = chip.mark_out;
    q_input in{};
    const uint32_t both = (pins & 0x3fff) | pins << 16;
    uint32_t seen = packed(chip.mark_out) & both;
    size_t s = 0, o = 0, r = 0;
    const uint32_t end = std::min(chip.clock, chip.mark_clock + chip.mark_limit);
    for (uint32_t clock = chip.mark_clock; clock < end;) {
        for (; s < chip.senses.size() && chip.senses[s].clock <= clock; s++) raw = chip.senses[s].pins;
        for (; !in.valid && r < chip.requests.size() && chip.requests[r].clock <= clock; r++) {
            auto &q = chip.requests[r];
            if (q.load) continue;
            in = {0, uint16_t(q.command & 4095), uint16_t(q.data), 1, uint8_t(q.command >> 15 & 1),
                  uint8_t(q.command >> 12 & 7), 0};
        }
        in.pins = two;
        q_step(chip.model, &in, &out);
        two = one;
        one = clock - chip.mark_clock > (end - chip.mark_clock) / 2 ? raw ^ spoil : raw;
        if (out.grant) in.valid = 0;
        ++clock;
        uint32_t real = seen;
        for (; o < chip.outputs.size() && chip.outputs[o].clock <= clock; o++) real = chip.outputs[o].pins & both;
        const uint32_t moved = real ^ seen;                     // an open-drain pin only moves its enable
        verdict.edges += __builtin_popcount((moved | moved >> 16) & 0x3fff);
        seen = real;
        if ((packed(out) & both) != real && !verdict.different++) verdict.first = clock;
        ++verdict.clocks;
    }
    q_restore(chip.model, now);
    q_snapshot_destroy(now);
    return &verdict;
}
}
