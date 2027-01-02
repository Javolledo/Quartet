"""Check for old event flags at `waite` and `teste` instructions. Library and command:

    python -m quartet.flags program.s [-D NAME=value] [--pin NAME=PIN]

Works on the assembled words of a program. Tracks RXF, EV0 and EV1 of LU and LUX, and MAIL0 and MAIL1.
"""

import argparse
from collections import deque
import re
import sys

from quartet import asm, isa

# Tracked flags in canonical bit order (TXE is normally raised at start and is not tracked).
FLAGS = ("MAIL0", "MAIL1", "LU.RXF", "LU.EV0", "LU.EV1", "LUX.RXF", "LUX.EV0", "LUX.EV1")
FLAG_BIT = {name: 1 << index for index, name in enumerate(FLAGS)}
ALL_OLD = (1 << len(FLAGS)) - 1

_LU_RXD_ADDR = isa.BASE_SHORT << 6 | isa.SHORT_SPACES["LU"][0] << 4 | isa.LU_REGS.index("RXD")
_LUX_RXD_ADDR = isa.BASE_SHORT << 6 | isa.SHORT_SPACES["LUX"][0] << 4 | isa.LU_REGS.index("RXD")
_SYS_FLAGS_SHORT = isa.BASE_SHORT << 6 | isa.SHORT_SPACES["SYS"][0] << 4 | isa.SYS_REGS.index("FLAGS")
_SYS_FLAGS_ADDR = isa.sys_address("FLAGS")
_MAX_CONST_SET = 4

_BRANCHES = frozenset({"bz", "bnz", "bn", "bnn", "bdue", "bndue"})
_WRITES_ZN = frozenset({
    "add", "sub", "and", "or", "xor", "not", "shl", "shr", "par",
    "addi", "andi", "tsti", "cmp", "cmpi", "waitp", "tstp", "waite", "teste",
})
_ALU_BIN = frozenset({"add", "sub", "and", "or", "xor"})
_ALU_UNARY = frozenset({"not", "shl", "shr", "mov", "swap", "par", "own", "ror4"})
_ACCEPT_RE = re.compile(r";!\s*(.*)")

_MAX_CONTEXT_STATES = 20000


class Finding:
    """An instruction that can see one or more old flags."""

    def __init__(self, file, line, address, instruction, flags, path, flag_paths=None):
        self.file = file
        self.line = line
        self.address = address
        self.instruction = instruction
        self.flags = tuple(flags)
        self.path = tuple(path) if path is not None else None
        self.flag_paths = {flag: tuple(p) for flag, p in flag_paths.items()} if flag_paths else None

    def suggestion(self):
        mail = [flag for flag in self.flags if flag.startswith("MAIL")]
        lu = [flag for flag in self.flags if not flag.startswith("MAIL")]
        if mail and lu:
            return "throw them away first: `teste %s` and `teste %s`" % (" | ".join(mail), " | ".join(lu))
        return "throw it away first: `teste %s`" % " | ".join(self.flags)

    def format(self):
        where = "%s:%d" % (self.file, self.line) if self.line else self.file
        lines = ["%s: old %s at `%s`" % (where, ", ".join(self.flags), self.instruction)]
        if self.path is not None:
            lines.append("  path: %s" % " -> ".join(str(number) for number in self.path))
        elif self.flag_paths:
            for flag in self.flags:
                path = self.flag_paths[flag]
                lines.append("  path (%s): %s" % (flag, " -> ".join(str(number) for number in path)))
        lines.append("  %s" % self.suggestion())
        return "\n".join(lines)


class Accepted:
    """An old-flag finding explicitly accepted by a `;! old` comment."""

    def __init__(self, file, line, address, flag, reason):
        self.file = file
        self.line = line
        self.address = address
        self.flag = flag
        self.reason = reason

    def format(self):
        where = "%s:%d" % (self.file, self.line) if self.line else self.file
        return "%s: accepted old %s: %s" % (where, self.flag, self.reason)


class AcceptError:
    """An invalid or stale `;! old` comment."""

    def __init__(self, file, line, message):
        self.file = file
        self.line = line
        self.message = message

    def format(self):
        where = "%s:%d" % (self.file, self.line) if self.line else self.file
        return "%s: error: %s" % (where, self.message)


class UnknownJump:
    """A reachable `jr` whose target could not be determined statically."""

    def __init__(self, file, line, address, register):
        self.file = file
        self.line = line
        self.address = address
        self.register = register

    def format(self):
        where = "%s:%d" % (self.file, self.line) if self.line else self.file
        return "%s: note: target of `jr r%d` is not known; followed every place after a `call`" % (
            where, self.register)


class UnknownLoad:
    """A reachable indirect `ld` whose `SYS` address offset could not be determined statically."""

    def __init__(self, file, line, address, register):
        self.file = file
        self.line = line
        self.address = address
        self.register = register

    def format(self):
        where = "%s:%d" % (self.file, self.line) if self.line else self.file
        return "%s: note: `SYS` address in `r%d` is not known; cannot tell if it reads `SYS.FLAGS`" % (
            where, self.register)


class Result:
    """Outcome of the old-flag analysis."""

    def __init__(self, file, waits, findings, accepted, errors, unknown_jumps, unknown_loads=()):
        self.file = file
        self.waits = waits
        self.findings = list(findings)
        self.accepted = list(accepted)
        self.errors = list(errors)
        self.unknown_jumps = list(unknown_jumps)
        self.unknown_loads = list(unknown_loads)

    def good(self):
        return not self.findings and not self.errors

    def report(self):
        blocks = [item.format() for item in self.findings]
        blocks += [item.format() for item in self.errors]
        blocks += [item.format() for item in self.accepted]
        blocks += [item.format() for item in self.unknown_jumps]
        blocks += [item.format() for item in self.unknown_loads]
        return ("\n".join(blocks) + "\n") if blocks else ""


class _Instr:
    __slots__ = (
        "pc", "word", "name", "values", "options",
        "wait_mask", "is_wait", "is_test", "has_get", "clears_rxf",
        "reads_z", "reads_n", "writes_zn", "reg_reads", "reg_writes",
        "targets", "jr_reg",
    )

    def __init__(self, pc, word, n_words):
        self.pc = pc
        self.word = word
        decoded = isa.decode(word)
        if decoded is None:
            self.name, self.values, self.options = None, (), {}
        else:
            self.name, self.values, self.options = decoded

        self.is_wait = self.name == "waite"
        self.is_test = self.name == "teste"
        self.has_get = (self.is_wait or self.is_test) and "get" in self.options
        self.wait_mask = _tracked_wait_mask(self.values[0]) if (self.is_wait or self.is_test) else 0
        self.clears_rxf = _cleared_rxf(self.name, self.values)

        self.reads_z = self.name in ("bz", "bnz")
        self.reads_n = self.name in ("bn", "bnn")
        self.writes_zn = self.name in _WRITES_ZN
        self.reg_reads, self.reg_writes = _reg_effects(self.name, self.values, self.options)
        self.targets, self.jr_reg = _control_flow(pc, self.name, self.values, n_words)

    def clears_mask(self):
        return self.wait_mask | self.clears_rxf


def _tracked_wait_mask(wmask):
    h, raw = wmask >> 8, wmask & 0xFF
    out = 0
    for name, (space, bit) in isa.WAIT_FLAGS.items():
        if space == h and (raw >> bit & 1) and name in FLAG_BIT:
            out |= FLAG_BIT[name]
    return out


def _cleared_rxf(name, values):
    if name != "ld":
        return 0
    addr = values[1]
    if addr == _LU_RXD_ADDR:
        return FLAG_BIT["LU.RXF"]
    if addr == _LUX_RXD_ADDR:
        return FLAG_BIT["LUX.RXF"]
    return 0


def _reg_effects(name, values, options):
    if name is None or name in ("nop", "signal", "notify", "signalx", "hi", "lo", "z", "waitp", "tstp", "jmp") \
            or name in _BRANCHES:
        return (), ()
    if name in ("ldi", "now", "nowh", "jal"):
        return (), (values[0],)
    if name in ("ldih", "addi", "andi", "djnz"):
        return (values[0],), (values[0],)
    if name in _ALU_BIN:
        return (values[0], values[1]), (values[0],)
    if name in _ALU_UNARY:
        return (values[1],), (values[0],)
    if name == "cmp":
        return (values[0], values[1]), ()
    if name in ("jr", "waitt", "sync", "at", "cmpi", "tsti"):
        return (values[0],), ()
    if name == "out":
        return (6,), (6,)
    if name == "in":
        return (7,), (7,)
    if name == "ld":
        base = values[1] >> 6
        return ((base,) if base < isa.BASE_PAGE else ()), (values[0],)
    if name == "st":
        base = values[1] >> 6
        return ((values[0], base) if base < isa.BASE_PAGE else (values[0],)), ()
    if name in ("waite", "teste"):
        return (), ((7,) if "get" in options else ())
    return (), ()


def _control_flow(pc, name, values, n_words):
    fall = pc + 1
    if name == "jmp":
        targets = (pc + values[0],)
    elif name in _BRANCHES:
        targets = (fall, pc + values[0])
    elif name == "djnz":
        targets = (fall, pc + values[1])
    elif name == "jal":
        targets = (pc + values[1],)
    elif name == "jr":
        return (), values[0]
    else:
        targets = (fall,)
    return tuple(target for target in targets if 0 <= target < n_words), None


def _mask_to_names(mask):
    return [name for name in FLAGS if mask & FLAG_BIT[name]]


def _relevant_registers(instrs):
    """Registers whose value can reach a `jr` instruction through `mov` chains."""
    relevant = {ins.jr_reg for ins in instrs if ins.jr_reg is not None}
    changed = True
    while changed:
        changed = False
        for ins in instrs:
            if ins.name == "mov" and ins.values[0] in relevant and ins.values[1] not in relevant:
                relevant.add(ins.values[1])
                changed = True
    return tuple(sorted(relevant))


def _update_regs(ins, regs, rel_index):
    if not regs:
        return regs
    out = None
    if ins.name == "jal":
        idx = rel_index.get(ins.values[0])
        if idx is not None:
            out = list(regs)
            out[idx] = (ins.pc + 1) & 0x3FF
    elif ins.name == "ldi":
        idx = rel_index.get(ins.values[0])
        if idx is not None:
            out = list(regs)
            out[idx] = ins.values[1]
    elif ins.name == "ldih":
        idx = rel_index.get(ins.values[0])
        if idx is not None:
            out = list(regs)
            out[idx] = ((ins.values[1] << 8) | (regs[idx] & 0xFF)) if regs[idx] is not None else None
    elif ins.name == "mov":
        dst = rel_index.get(ins.values[0])
        if dst is not None:
            out = list(regs)
            out[dst] = regs[rel_index[ins.values[1]]]
    else:
        for reg in ins.reg_writes:
            idx = rel_index.get(reg)
            if idx is not None and regs[idx] is not None:
                if out is None:
                    out = list(regs)
                out[idx] = None
    return tuple(out) if out is not None else regs


def _run_dataflow(instrs, call_returns, relevant):
    """Compute old-flag sets and reachable transition graph over (pc, tracked-reg-values) states."""
    rel_index = {reg: idx for idx, reg in enumerate(relevant)}
    n_words = len(instrs)
    start = (0, (None,) * len(relevant))
    old_in = {start: ALL_OLD}
    edges = {start: set()}
    unknown_jrs = set()
    queue = deque([start])

    while queue:
        state = queue.popleft()
        pc, regs = state
        ins = instrs[pc]
        after_old = old_in[state] & ~ins.clears_mask()
        next_regs = _update_regs(ins, regs, rel_index)

        if ins.jr_reg is not None:
            val = regs[rel_index[ins.jr_reg]] if relevant else None
            if val is not None:
                target = val & 0x3FF
                targets = (target,) if 0 <= target < n_words else ()
            else:
                unknown_jrs.add(pc)
                targets = call_returns
        else:
            targets = ins.targets

        succs = edges.setdefault(state, set())
        for target in targets:
            nxt = (target, next_regs)
            succs.add(nxt)
            prev = old_in.get(nxt)
            if prev is None:
                if relevant and len(old_in) >= _MAX_CONTEXT_STATES:
                    return _run_dataflow(instrs, call_returns, ())
                old_in[nxt] = after_old
                edges.setdefault(nxt, set())
                queue.append(nxt)
            elif (prev | after_old) != prev:
                old_in[nxt] = prev | after_old
                queue.append(nxt)

    return start, old_in, edges, unknown_jrs


def _result_used(start_state, instrs, edges):
    """True if z, n, or (with `get`) r7 written at start_state is read before being overwritten on some path."""
    ins = instrs[start_state[0]]
    init_live = 0b111 if ins.has_get else 0b011
    seen = {}
    queue = deque()
    for nxt in edges.get(start_state, ()):
        prev = seen.get(nxt, 0)
        new_bits = init_live & ~prev
        if new_bits:
            seen[nxt] = prev | new_bits
            queue.append((nxt, new_bits))

    while queue:
        state, live = queue.popleft()
        cur = instrs[state[0]]
        if (live & 1) and cur.reads_z:
            return True
        if (live & 2) and cur.reads_n:
            return True
        if (live & 4) and (7 in cur.reg_reads):
            return True
        if cur.writes_zn:
            live &= ~3
        if 7 in cur.reg_writes:
            live &= ~4
        if not live:
            continue
        for nxt in edges.get(state, ()):
            prev = seen.get(nxt, 0)
            new_bits = live & ~prev
            if new_bits:
                seen[nxt] = prev | new_bits
                queue.append((nxt, new_bits))
    return False


def _reg_used(start_state, reg, instrs, edges):
    """True if register `reg` written at start_state is read before being overwritten on some path."""
    seen = set()
    queue = deque()
    for nxt in edges.get(start_state, ()):
        if nxt not in seen:
            seen.add(nxt)
            queue.append(nxt)
    while queue:
        state = queue.popleft()
        cur = instrs[state[0]]
        if reg in cur.reg_reads:
            return True
        if reg in cur.reg_writes:
            continue
        for nxt in edges.get(state, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return False


def _is_sys_range(value):
    return 0x5C0 <= (value & 0xFFF) <= 0x6FF


def _widen_consts(values):
    if len(values) <= _MAX_CONST_SET:
        return ("const", values)
    if any(_is_sys_range(val) for val in values):
        return ("sys",)
    return ("safe",)


def _join_val(left, right):
    if left == right:
        return left
    if left[0] == "const" and right[0] == "const":
        return _widen_consts(left[1] | right[1])
    if left[0] == "sys" or right[0] == "sys":
        return ("sys",)
    if left[0] == "const" and any(_is_sys_range(val) for val in left[1]):
        return ("sys",)
    if right[0] == "const" and any(_is_sys_range(val) for val in right[1]):
        return ("sys",)
    if left[0] == "lu1" or right[0] == "lu1":
        return ("lu1",)
    if left[0] == "unknown" or right[0] == "unknown":
        return ("unknown",)
    return ("safe",)


def _eval_bin(name, left, right):
    if name == "add":
        return (left + right) & 0xFFFF
    if name == "sub":
        return (left - right) & 0xFFFF
    if name == "and":
        return left & right
    if name == "or":
        return left | right
    return left ^ right


def _eval_unary(name, value):
    if name == "not":
        return (~value) & 0xFFFF
    if name == "shl":
        return (value << 1) & 0xFFFF
    if name == "shr":
        return value >> 1
    if name == "swap":
        return ((value & 0xFF) << 8) | (value >> 8)
    if name == "ror4":
        return ((value >> 4) | ((value & 0xF) << 12)) & 0xFFFF
    if name == "par":
        return bin(value).count("1") & 1
    return value


def _step_values(ins, vals):
    out = list(vals)
    name, values = ins.name, ins.values
    if name == "ldi":
        out[values[0]] = ("const", frozenset({values[1]}))
    elif name == "ldih":
        cur = vals[values[0]]
        if cur[0] == "const":
            out[values[0]] = ("const", frozenset(((values[1] << 8) | (v & 0xFF)) & 0xFFFF for v in cur[1]))
        elif (values[1] & 0xF) == 6:
            out[values[0]] = ("sys",)
        elif (values[1] & 0xF) == 5:
            out[values[0]] = ("lu1",)
        else:
            out[values[0]] = ("safe",)
    elif name == "jal":
        out[values[0]] = ("const", frozenset({(ins.pc + 1) & 0x3FF}))
    elif name == "mov":
        out[values[0]] = vals[values[1]]
    elif name == "own":
        out[values[0]] = ("safe",)
    elif name == "andi":
        cur = vals[values[0]]
        if cur[0] == "const":
            out[values[0]] = ("const", frozenset(v & values[1] for v in cur[1]))
        else:
            out[values[0]] = ("safe",)
    elif name == "addi":
        cur = vals[values[0]]
        if cur[0] == "const":
            out[values[0]] = ("const", frozenset((v + values[1]) & 0xFFFF for v in cur[1]))
        elif cur[0] == "lu1" and values[1] > 0:
            out[values[0]] = ("sys",)
    elif name == "djnz":
        cur = vals[values[0]]
        if cur[0] == "const":
            out[values[0]] = ("const", frozenset((v - 1) & 0xFFFF for v in cur[1]))
    elif name in _ALU_BIN:
        left, right = vals[values[0]], vals[values[1]]
        if left[0] == "const" and right[0] == "const":
            out[values[0]] = _widen_consts(frozenset(_eval_bin(name, a, b) for a in left[1] for b in right[1]))
        elif name == "and" and ((left[0] == "safe") or (right[0] == "safe")
                                or (left[0] == "const" and all((v & 0xC00) == 0 for v in left[1]))
                                or (right[0] == "const" and all((v & 0xC00) == 0 for v in right[1]))):
            out[values[0]] = ("safe",)
        elif left[0] == "sys" or right[0] == "sys" \
                or (left[0] == "const" and any(_is_sys_range(v) for v in left[1])) \
                or (right[0] == "const" and any(_is_sys_range(v) for v in right[1])):
            out[values[0]] = ("sys",)
        elif left[0] in ("const", "safe") and right[0] in ("const", "safe"):
            out[values[0]] = ("safe",)
        else:
            out[values[0]] = ("unknown",)
    elif name in _ALU_UNARY:
        src = vals[values[1]]
        if src[0] == "const":
            out[values[0]] = ("const", frozenset(_eval_unary(name, v) for v in src[1]))
        elif name == "par" or (name == "shr" and src[0] == "safe"):
            out[values[0]] = ("safe",)
        elif src[0] == "sys":
            out[values[0]] = ("sys",)
        else:
            out[values[0]] = ("unknown",)
    elif name == "ld":
        out[values[0]] = ("safe",)
    elif name in ("waite", "teste") and ins.has_get:
        out[7] = ("safe",)
    else:
        for reg in ins.reg_writes:
            out[reg] = ("unknown",)
    return tuple(out)


def _propagate_values(start, instrs, edges):
    """Forward abstract values of r0..r7 to resolve indirect SYS.FLAGS loads without data-page noise."""
    val_in = {start: (("unknown",),) * 8}
    queue = deque([start])
    while queue:
        state = queue.popleft()
        after = _step_values(instrs[state[0]], val_in[state])
        for nxt in edges.get(state, ()):
            prev = val_in.get(nxt)
            if prev is None:
                val_in[nxt] = after
                queue.append(nxt)
            else:
                merged = tuple(_join_val(a, b) for a, b in zip(prev, after))
                if merged != prev:
                    val_in[nxt] = merged
                    queue.append(nxt)
    return val_in


def _sys_flags_load_kind(ins, vals):
    """'hit' if `ld` reads SYS.FLAGS (0x604), 'unknown' if a SYS-space base has unknown offset, else None."""
    if ins.name != "ld":
        return None
    addr = ins.values[1]
    if addr == _SYS_FLAGS_SHORT:
        return "hit"
    base, imm6 = addr >> 6, addr & 0x3F
    if base >= isa.BASE_PAGE:
        return None
    val = vals[base]
    if val[0] == "const":
        return "hit" if any(((v + imm6) & 0xFFF) == _SYS_FLAGS_ADDR for v in val[1]) else None
    if val[0] == "sys" or (val[0] == "lu1" and imm6 > 4):
        return "unknown"
    return None


def _shortest_path(start, target_states, keep_mask, instrs, edges, lines):
    """Shortest path of source line numbers from start to target_states without clearing any flag in keep_mask."""
    if start in target_states:
        return [lines[start[0]]]
    parent = {start: None}
    queue = deque([start])
    found = None
    while queue:
        state = queue.popleft()
        if instrs[state[0]].clears_mask() & keep_mask:
            continue
        for nxt in sorted(edges.get(state, ()), key=lambda item: item[0]):
            if nxt in parent:
                continue
            parent[nxt] = state
            if nxt in target_states:
                found = nxt
                break
            queue.append(nxt)
        if found is not None:
            break
    if found is None:
        return None
    pcs = []
    cur = found
    while cur is not None:
        pcs.append(cur[0])
        cur = parent[cur]
    pcs.reverse()
    out = []
    for pc in pcs:
        line = lines[pc]
        if not out or out[-1] != line:
            out.append(line)
    return out


def _instruction_text(ins):
    if ins.name == "ld":
        dst, addr = ins.values
        if addr == _SYS_FLAGS_SHORT:
            return "ld r%d, SYS.FLAGS" % dst
        base, imm6 = addr >> 6, addr & 0x3F
        return "ld r%d, [r%d+%d]" % (dst, base, imm6) if imm6 else "ld r%d, [r%d]" % (dst, base)
    names = _mask_to_names(ins.wait_mask)
    raw = ins.values[0] & 0xFF
    h = ins.values[0] >> 8
    all_names = [name for name, (space, bit) in isa.WAIT_FLAGS.items() if space == h and (raw >> bit & 1)]
    text = "%s %s" % (ins.name, " | ".join(all_names) if all_names else "0")
    for option in ("to", "get"):
        if option in ins.options:
            text += ", " + option
    return text if all_names or names else ins.name


def parse_acceptances(source, filename="<source>"):
    """Parse `;! old FLAGS: reason` comments. Returns ({line: {flag: reason}}, [AcceptError])."""
    accepts = {}
    errors = []
    for line_no, raw in enumerate(source.splitlines(), 1):
        match = _ACCEPT_RE.search(raw)
        if not match:
            continue
        body = match.group(1).strip()
        if not re.match(r"old\b", body):
            errors.append(AcceptError(filename, line_no, "expected `;! old FLAGS: reason`"))
            continue
        rest = body[3:].strip()
        if ":" not in rest:
            errors.append(AcceptError(filename, line_no, "acceptance needs a reason after `:`"))
            continue
        flags_part, _, reason = rest.partition(":")
        reason = reason.strip()
        if not reason:
            errors.append(AcceptError(filename, line_no, "acceptance needs a reason after `:`"))
            continue
        tokens = [tok for tok in re.split(r"[\s,|]+", flags_part.strip()) if tok]
        if not tokens:
            errors.append(AcceptError(filename, line_no, "acceptance lists no flags"))
            continue
        bad = [tok for tok in tokens if tok not in FLAG_BIT]
        if bad:
            errors.append(AcceptError(filename, line_no, "unknown or untracked flag: %s" % ", ".join(bad)))
            continue
        line_map = accepts.setdefault(line_no, {})
        for tok in tokens:
            line_map[tok] = reason
    return accepts, errors


def analyse_words(words, lines=None, filename="<words>", acceptances=None, parse_errors=()):
    """Analyse assembled words for old flags at `waite` and `teste` instructions."""
    n_words = len(words)
    if lines is None:
        lines = list(range(1, n_words + 1))
    instrs = [_Instr(pc, word, n_words) for pc, word in enumerate(words)]
    waits = sum(1 for ins in instrs if ins.is_wait or ins.is_test)
    errors = list(parse_errors)
    accepts = {line: dict(flags) for line, flags in (acceptances or {}).items()}
    if not n_words:
        for line, flags in sorted(accepts.items()):
            for flag in flags:
                errors.append(AcceptError(filename, line, "acceptance for %s does not apply" % flag))
        return Result(filename, 0, (), (), errors, ())

    call_returns = tuple(pc + 1 for pc, ins in enumerate(instrs) if ins.name == "jal" and pc + 1 < n_words)
    relevant = _relevant_registers(instrs)
    start, old_in, edges, unknown_jrs = _run_dataflow(instrs, call_returns, relevant)
    val_in = _propagate_values(start, instrs, edges)

    # Collect per-PC triggering states and old-flag masks.
    by_pc = {}
    unknown_ld_pcs = set()
    for state, old_mask in old_in.items():
        pc = state[0]
        ins = instrs[pc]
        if ins.is_wait or ins.is_test:
            hit = old_mask & ins.wait_mask
            if not hit:
                continue
            if ins.is_test and not _result_used(state, instrs, edges):
                continue
            entry = by_pc.setdefault(pc, [0, set()])
            entry[0] |= hit
            entry[1].add(state)
        elif old_mask:
            kind = _sys_flags_load_kind(ins, val_in[state])
            if kind is None or not _reg_used(state, ins.values[0], instrs, edges):
                continue
            if kind == "hit":
                entry = by_pc.setdefault(pc, [0, set()])
                entry[0] |= old_mask
                entry[1].add(state)
            else:
                unknown_ld_pcs.add(pc)

    findings = []
    accepted = []
    used_accepts = set()

    for pc in sorted(by_pc):
        hit_mask, trigger_states = by_pc[pc]
        ins = instrs[pc]
        line = lines[pc]
        line_accepts = accepts.get(line, {})
        open_mask = 0
        for flag in _mask_to_names(hit_mask):
            if flag in line_accepts:
                accepted.append(Accepted(filename, line, pc, flag, line_accepts[flag]))
                used_accepts.add((line, flag))
            else:
                open_mask |= FLAG_BIT[flag]
        if not open_mask:
            continue
        open_flags = _mask_to_names(open_mask)
        common_path = _shortest_path(start, trigger_states, open_mask, instrs, edges, lines)
        if common_path is not None:
            findings.append(Finding(filename, line, pc, _instruction_text(ins), open_flags, common_path))
        else:
            flag_paths = {}
            for flag in open_flags:
                bit = FLAG_BIT[flag]
                flag_states = {st for st in trigger_states if old_in[st] & bit}
                flag_paths[flag] = _shortest_path(start, flag_states, bit, instrs, edges, lines)
            findings.append(Finding(filename, line, pc, _instruction_text(ins), open_flags, None, flag_paths))

    for line, flags in sorted(accepts.items()):
        for flag in flags:
            if (line, flag) not in used_accepts:
                errors.append(AcceptError(filename, line, "acceptance for %s does not apply" % flag))

    unknowns = [UnknownJump(filename, lines[pc], pc, instrs[pc].jr_reg) for pc in sorted(unknown_jrs)]
    unknown_loads = [UnknownLoad(filename, lines[pc], pc, instrs[pc].values[1] >> 6)
                     for pc in sorted(unknown_ld_pcs - set(by_pc))]
    return Result(filename, waits, findings, accepted, errors, unknowns, unknown_loads)


def analyse(source, filename="<source>", defines=None, pins=None):
    """Assemble source text and check for old event flags."""
    assembly = asm.assemble(source, filename, defines=defines, pins=pins)
    accepts, parse_errors = parse_acceptances(source, filename)
    return analyse_words(assembly.words, assembly.lines, filename, accepts, parse_errors)


def analyse_file(path, defines=None, pins=None):
    """Assemble a source file and check for old event flags."""
    with open(path, encoding="utf-8") as handle:
        return analyse(handle.read(), str(path), defines=defines, pins=pins)


def _pairs(parser, texts, option):
    result = {}
    for text in texts:
        name, equals, value = text.partition("=")
        if not equals or not name.strip() or not value.strip():
            parser.error("%s takes NAME=value, not `%s`" % (option, text))
        result[name.strip()] = value.strip()
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m quartet.flags",
        description="Check Quartet assembly programs for old event flags at waite and teste.",
    )
    parser.add_argument("source", help="source file")
    parser.add_argument("-D", dest="defines", action="append", default=[], metavar="NAME=value",
                        help="define a constant, or replace the .equ of that name")
    parser.add_argument("--pin", dest="pins", action="append", default=[], metavar="NAME=PIN",
                        help="name a pin, or replace the .pin of that name")
    args = parser.parse_args(argv)
    defines = _pairs(parser, args.defines, "-D")
    pins = _pairs(parser, args.pins, "--pin")
    try:
        result = analyse_file(args.source, defines=defines, pins=pins)
    except asm.AsmError as problem:
        for diagnostic in problem.errors:
            print(diagnostic, file=sys.stderr)
        return 1
    except (OSError, UnicodeError) as problem:
        print("error: %s" % problem, file=sys.stderr)
        return 1
    text = result.report()
    if text:
        print(text, end="")
    return 0 if result.good() else 1


if __name__ == "__main__":
    sys.exit(main())
