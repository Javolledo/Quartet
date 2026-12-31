// Only the public C interface is used here. Every span begins at a committed
// edge. A prediction can be shortened, never extended past its first event.
#include "quartet.h"
#include <algorithm>
#include <cstdlib>
#include <cstdint>
#include <cstdio>

struct State {
    uint64_t edge{};
    uint16_t raw{}, first{}, second{}, defer{};
    q_input request{};
    q_output out{};

    void tick(q_model *m) {
        request.pins = second;
        q_step(m, &request, &out);
        second = first;
        first = (first & defer) | (raw & ~defer);
        defer = 0;
        ++edge;
    }
};
struct Span {
    q_snapshot *mark{};
    State start{};
    ~Span() { q_snapshot_destroy(mark); }
};
struct Engine {
    q_model *m;
    State now{};
    // Six nonempty past spans and the prediction suffice to reconstruct
    // the most recently issued instruction in each slot on failure.
    Span spans[7];
    int head = -1;
    explicit Engine(q_model *model): m(model) {}
    void rewind(Span &s, unsigned n) {
        if (!q_restore(m, s.mark)) std::abort();
        now = s.start;
        while (n--) now.tick(m);
    }
    unsigned predict(unsigned limit, const char *watch = nullptr, uint32_t mask = 0, uint32_t value = 0) {
        if (head < 0 || spans[head].start.edge != now.edge) head = (head + 1) % 7;
        auto &s = spans[head];
        if (!s.mark) s.mark = q_save(m);
        else if (!q_resave(m, s.mark)) return 0;
        if (!s.mark) return 0;
        s.start = now;
        auto prev = now.out;
        for (unsigned n = 1; n <= limit; ++n) {
            now.tick(m);
            auto &o = now.out;
            if (o.grant || o.level != prev.level || o.enable != prev.enable || o.irq != prev.irq)
                return n;
            if (watch) {
                uint32_t v;
                if (!q_read(m, watch, &v)) return 0;
                if ((v & mask) == value) return n;
            }
        }
        return limit;
    }
};

extern "C" {
Engine *engine_new(q_model *m) { return new Engine(m); }
void engine_free(Engine *e) { delete e; }
void change(Engine *e, unsigned raw, unsigned early, unsigned late) {
    auto &s = e->now;
    auto diff = s.raw ^ raw;
    s.raw = raw;
    s.first = (s.first & ~early) | (raw & early);
    s.defer = (s.defer & ~diff) | late;
}
void request(Engine *e, unsigned cmd, unsigned data) {
    e->now.request = {0, uint16_t(cmd & 4095), uint16_t(data), 1,
                      uint8_t(cmd >> 15), uint8_t((cmd >> 12) & 7), 0};
}
unsigned predict(Engine *e, unsigned n, const char *watch, unsigned mask, unsigned value) {
    return e->predict(n, watch, mask, value);
}
uint64_t commit_span(Engine *e, unsigned n) {
    if (e->now.edge != e->spans[e->head].start.edge + n) e->rewind(e->spans[e->head], n);
    auto o = e->now.out;
    // A delta-cycle wakeup at the preceding grant is not another grant.
    if (!n) o.grant = o.data = 0;
    if (o.grant) e->now.request.valid = 0;
    return o.level | (uint64_t(o.enable) << 16) | (uint64_t(o.irq) << 32)
           | (uint64_t(o.grant) << 33) | (uint64_t(o.data) << 34);
}
// Reconstruct on demand, leaving both prediction and borrowed contexts intact.
// -1 means stopped, -2 means no issue yet since starting.
void history(Engine *e, uint64_t edge, int *pcs) {
    std::fill(pcs, pcs+8, -2);
    if (e->head < 0) return;
    auto *backup = q_save(e->m);
    if (!backup) return;
    auto saved = e->now;
    uint32_t clusters = 0;
    q_read(e->m, "clusters", &clusters);
    const auto end = edge;
    unsigned consecutive[2][4]{};
    for (int k = 0; k < 7; ++k) {
        auto &span = e->spans[(e->head+7-k)%7];
        if (!span.mark || edge <= span.start.edge) continue;
        auto start = std::max(span.start.edge, end > 6 ? end-6 : 0);
        e->rewind(span, start - span.start.edge);
        while (e->now.edge < edge) {
            unsigned t = e->now.edge % 4;
            for (unsigned j = 0; j < clusters; ++j) {
                char path[32];
                uint32_t run = 0, pc = 0;
                std::snprintf(path,sizeof path,"c%u.run",j);
                q_read(e->m,path,&run);
                for (unsigned i=0; i<4; ++i) {
                    const auto age = end - 1 - e->now.edge;
                    const auto issue = (end - 1 - i) & 3;
                    if (age >= issue && age <= issue+2 && (run >> i & 1))
                        ++consecutive[j][i];
                }
                if (end - e->now.edge <= 4) {
                    std::snprintf(path,sizeof path,"c%u.t%u.pc",j,t);
                    q_read(e->m,path,&pc);
                    pcs[4*j+t] = (run >> t & 1) ? int(pc) : -1;
                }
            }
            e->now.tick(e->m);
        }
        edge = start;
        if (end - edge >= 6) break;
    }
    for (unsigned j=0; j<clusters; ++j)
        for (unsigned i=0; i<4; ++i)
            if (pcs[4*j+i] >= 0 && consecutive[j][i] != 3) pcs[4*j+i] = -2;
    if (!q_restore(e->m, backup)) std::abort();
    q_snapshot_destroy(backup);
    e->now = saved;
}
}
