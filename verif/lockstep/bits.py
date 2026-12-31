"""Use the study compiler only to produce input words. Never import its routing as an oracle."""
import pathlib
import sys

sys.path.insert(0, '../../prototype/fabric_study/tools')
import compile as compiler

out = pathlib.Path('build/bits')
out.mkdir(parents=True, exist_ok=True)
st = compiler.structure.parse('rule=1,ce=1,cnt=1,out2=1,inv=lines,bypass=1,outs=7')
print(st.n, st.bits, st.words, flush=True)
assert st.words == 39 and st.n == 16 and st.bits == 609
study = pathlib.Path('../../prototype/fabric_study')
deps = [pathlib.Path(__file__),study/'functions/lib.v',*(study/'tools').glob('*.py')]
with open('build/functions.tmp', 'w') as stream:
    for name in compiler.functions():
        path = out / (name + '.bit')
        if not path.exists() or any(p.stat().st_mtime_ns>path.stat().st_mtime_ns
                                    for p in [*deps,study/'functions'/(name+'.v')]):
            _, ok, reason = compiler.job(name, st, str(out), False, False)
            if not ok:
                raise RuntimeError(f"{name}: {reason}")
        words = path.read_text().split()
        assert len(words) == 39
        print(name, *words, file=stream)
pathlib.Path('build/functions.tmp').replace('build/functions.txt')
