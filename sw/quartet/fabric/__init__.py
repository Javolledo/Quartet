"""Compile one line unit. The board needs no synthesis dependencies for raw words."""
from collections import Counter
from dataclasses import dataclass
import hashlib
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path
import shutil
import tempfile

from .frontend import HERE, FabricError, Source
from .pins import NAMES, OUT

CACHE = HERE / "__pycache__"


@dataclass(frozen=True)
class Image:
    words: tuple[int, ...]
    report: str


def _labels(mapping):
    """User names for each LUT, including the roots that consume helper LUTs."""
    names = [[] for _ in mapping["elements"]]
    for i, e in enumerate(mapping["elements"]):
        if e["reg"]:
            name, bit, inverse = mapping["states"][e["ff"]]
            names[i].append(f"{'~' if inverse else ''}{name}[{bit}]")
    for j, (i, kind, inv) in mapping["outputs"].items():
        if kind != "x":
            names[i].append(("~" if inv else "") + OUT[j])
    for (_, _, pin), (src, _) in mapping["controls"]:
        if src and src[0] == "l":
            names[src[1]].append(pin or "ce")
    for i, e in enumerate(mapping["elements"]):
        for kind, j in e["leaves"]:
            if kind == "l":
                names[j].append("feeds " + names[i][0])
    return names


def _place(net):
    from . import mapper, placer, structure
    if not (net["flops"] or net["outputs"] or net["counters"]):
        return dict(elements=[], outputs={}, states=[], counters=[], controls=[], counter_names=[],
                    ports=net["ports"]), dict(slot=[], pins=[], counter=[], group=[])
    best = None
    for buffers in (False, True):
        for copies in (False, True):
            model = mapper.Mapper(net, structure, buffers=buffers, copies=copies)
            if copies and not model.shared_outputs:
                continue
            for m in model.solutions(4):
                size = len(m["elements"])
                if best is None or size < len(best["elements"]):
                    best = m
                if size > 16:
                    break
                try:
                    return m, placer.place(m, structure)
                except (placer.Unplaceable, placer.TimedOut):
                    continue
    costs = Counter(labels[0].removeprefix("feeds ").lstrip("~").split("[")[0] for labels in _labels(best))
    size = len(best["elements"])
    reason = f"best mapping needs {size} LUTs of 16" if size > 16 else "could not route the mappings tried"
    raise mapper.NoFit(f"{costs.most_common(1)[0][0]}: {reason}; simplify " +
                       ", ".join(f"{n} ({c} LUTs)" for n, c in costs.most_common(3)))


def _report(m, where, inferred, ones):
    slots = where["slot"]
    first = sum(s < 8 for s in slots)
    lines = [f"{len(slots)}/16 LUTs, first level {first}/8, second level {len(slots)-first}/8",
             "Meets the clock by construction (at most two LUT levels)."]
    if m["counters"]:
        c = m["counters"][0]
        name = inferred[0] if inferred else m["counter_names"][0]
        lines.append(f"Counter {name}: {'saturate' if c['SAT'] else 'wrap'} at {c['LIMIT']}, "
                     f"clear {'on count' if c['CLR_EN'] else 'independently'}")
    else:
        lines.append("Counter unused")
    for slot, labels in sorted(zip(slots, _labels(m))):
        lines.append(f"  E{slot:02d}  {', '.join(labels)}")
    for j, (bit, kind, _) in m["outputs"].items():
        if kind == "x":
            lines.append(f"  {OUT[j]} from {NAMES[bit]}")
    for j in ones:
        lines.append(f"  {OUT[j]} constant 1")
    return "\n".join(lines)


def _compile(source, prove, spoil):
    from . import mapper, placer, structure
    try:
        net = mapper.functions(source.synthesize())
        ones = [j for j, f in net["outputs"] if j < 4 and f == mapper.ONE]
        net["outputs"] = [(j, f) for j, f in net["outputs"] if f != mapper.ZERO and j not in ones]
        m, where = _place(net)
    except mapper.NoFit as exc:
        name, sep, reason = str(exc).partition(": ")
        source.fail(name if sep else "fabric", reason if sep else name)
    config = placer.configuration(m, where, structure)
    words = [(config >> (16*i)) & 65535 for i in range(39)]
    words[34] |= sum(8 << (4*j) for j in ones)
    if prove or spoil:
        from . import proof
        if not proof.prove(source, m, where, words):
            source.fail("fabric", "proof failed; do not load this configuration")
        if spoil:
            wrong = words.copy()
            wrong[34] ^= 8  # invert line 0, even when the source leaves it at zero
            if proof.prove(source, m, where, wrong):
                source.fail("fabric", "proof accepted a spoiled configuration")
    return Image(tuple(words), _report(m, where, source.inferred, ones))


def compile_file(path, *, prove=False, spoil=False):
    """Compile afresh. With spoil, require both equivalence and a counterexample."""
    try:
        return _build(path, Path(path).read_text(), prove, spoil)
    except (OSError, UnicodeError) as exc:
        raise FabricError(f"{path}:1: cannot read source: {exc}") from None


def _build(path, text, prove=False, spoil=False):
    try:
        with tempfile.TemporaryDirectory(dir=HERE) as folder:
            return _compile(Source(path, text, Path(folder)), prove, spoil)
    except FabricError:
        raise
    except ImportError:
        raise FabricError(f"{path}:1: install the packages in requirements.txt") from None
    except OSError as exc:
        raise FabricError(f"{path}:1: {exc}") from None
    except Exception as exc:
        raise FabricError(f"{path}:1: compiler error ({type(exc).__name__}); check the design and tool versions") from None


def _fingerprint():
    digest = hashlib.sha256()
    for path in sorted(HERE.iterdir()):
        if path.suffix in (".py", ".v", ".sv"):
            digest.update(path.read_bytes())
    for name in ("python-sat", "yowasp-yosys"):
        try:
            digest.update(version(name).encode())
        except PackageNotFoundError:
            pass
    tool = shutil.which("yosys") or shutil.which("yowasp-yosys")
    if tool:
        digest.update(str((tool, Path(tool).stat().st_mtime_ns)).encode())
    return digest.digest()


def cached_words(path):
    """Content-addressed board cache. A truncated entry is a miss."""
    try:
        text = Path(path).read_text()
        key = hashlib.sha256(_fingerprint() + text.encode()).hexdigest()
    except (OSError, UnicodeError) as exc:
        raise FabricError(f"{path}:1: {exc}") from None
    entry = CACHE / f"fabric-{key}.bin"
    try:
        data = entry.read_bytes()
        if len(data) == 110 and hashlib.sha256(data[32:]).digest() == data[:32]:
            return tuple(int.from_bytes(data[i:i+2], "little") for i in range(32, 110, 2))
    except OSError:
        pass
    words = _build(path, text).words
    data = b"".join(w.to_bytes(2, "little") for w in words)
    try:
        CACHE.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=CACHE) as folder:
            temp = Path(folder) / "words"
            temp.write_bytes(hashlib.sha256(data).digest() + data)
            temp.replace(entry)
    except OSError:
        pass
    return words
