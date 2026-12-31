#ifndef QUARTET_H
#define QUARTET_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

typedef struct q_model q_model;
/* Packed exactly as in quartet_pkg. Called once per clock per attached unit.
   On reset, reset=1, all other inputs zero, output ignored. Context is borrowed. */
typedef uint16_t (*q_fabric)(void *ctx, uint32_t inputs, uint8_t enable,
                             const uint16_t *cfg, uint8_t reset);
enum { Q_HOST_ERROR=1, Q_NEW_COMMAND=2 }; /* flags in dropped */
typedef struct {
    uint16_t pins, address, data;
    uint8_t valid, write, cluster, dropped;
} q_input;
typedef struct {
    uint16_t level, enable, data;
    uint8_t grant, irq;
} q_output;

q_model *q_create(unsigned clusters, unsigned luts, unsigned cfg_words);
void q_destroy(q_model *);
void q_reset(q_model *);
/* Random words in the program and data memories, as at power-up. */
void q_scramble(q_model *, uint32_t seed);
int q_attach(q_model *, unsigned cluster, unsigned unit, q_fabric, void *ctx);
/* Mutable borrowed contexts need a deep copy policy for checkpoints.
   clone returns null on allocation failure. copy and drop must not throw. */
typedef struct {
    void *(*clone)(const void *src);
    void (*copy)(void *dst, const void *src);
    void (*drop)(void *ctx);
} q_context_ops;
int q_attach_stateful(q_model *, unsigned cluster, unsigned unit, q_fabric, void *ctx,
                      q_context_ops ops);
typedef struct q_snapshot q_snapshot;
/* Reusable on this instance until an attachment changes. */
q_snapshot *q_save(const q_model *);
int q_resave(const q_model *, q_snapshot *);
int q_restore(q_model *, const q_snapshot *);
void q_snapshot_destroy(q_snapshot *);
void q_step(q_model *, const q_input *, q_output *);
/* Returns 1 on success. See README for the path grammar. */
int q_read(const q_model *, const char *path, uint32_t *value);
/* Fill 1024 program words and 1024 initial data words. */
void q_generate(uint32_t seed, unsigned cluster, uint16_t *program, uint16_t *data);

#ifdef __cplusplus
}
#endif
#endif
