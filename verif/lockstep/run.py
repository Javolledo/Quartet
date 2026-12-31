"""Build only stale targets. No Python in the clock loop."""
import os
from pathlib import Path
import subprocess as sp
import sys
import time
from concurrent.futures import ThreadPoolExecutor

minutes = float(sys.argv[1]) if len(sys.argv)>1 else 1
if not 0 < minutes:
    raise SystemExit('Specify a positive number of minutes')
build = Path('build')
src = Path('../../src')
model = Path('../model')
rtl = [src/'files.f']+[src/name for name in (src/'files.f').read_text().splitlines()]
def stale(target, deps):
    target = Path(target)
    return not target.is_file() or any(Path(p).stat().st_mtime_ns>target.stat().st_mtime_ns for p in deps)

def python(script):
    sp.run([sys.executable,script],check=True)
functions = sorted(Path('../../sw/fabric').glob('*.v'))
compiler = Path('../../sw/quartet/fabric')
sources = [p for p in compiler.iterdir() if p.suffix in ('.py','.v','.sv')]
images = build/'functions.txt'
if (stale(images,['bits.py',*functions,*sources]) or
        [line.split()[0] for line in images.read_text().splitlines()] != [p.stem for p in functions]):
    python('bits.py')
examples = ['inputs.py',*Path('../bench/examples').glob('*/*.s'),*Path('../../sw/quartet').glob('*.py')]
if any(stale(build/file,examples) for file in ('asm.txt','examples.txt')):
    python('inputs.py')
if stale(build/'changes.tsv',['mutate.py',*rtl]) or not (build/'mutants/reset.h').exists():
    python('mutate.py')
count = len((build/'functions.txt').read_text().splitlines())
print(count, 'compiled functions', flush=True)
if count==0:
    raise SystemExit('No compiled functions')
common = [*rtl,'build.sh','bindings.py','main.cpp',*Path('.').glob('*.h'),
          model/'model.cpp', model/'model.hpp', model/'quartet.h']
targets = {'real1':[], 'fast2':['fixture.sv'], 'alt2':['replacement.sv'],
           'cov1':[], 'mut2':[build/'changes.tsv']}
for variant, extra in targets.items():
    if stale(build/variant/'Vcore',common+extra):
        env = dict(os.environ,JOBS='1',OPT='-O0' if variant=='cov1' else '-O3')
        sp.run(['./build.sh',variant[-1],variant[:-1]],env=env,check=True)
# One coordinator and up to three single-threaded simulators. Start the fixed
# jobs first. Each remaining worker uses the time left in the common budget.
deadline = time.monotonic() + 60*minutes
def simulate(name):
    env = dict(os.environ, SUITE='1', BINS=str(build/(name+'.bins')))
    args = [str(build/name/'Vcore'),'3','100000']
    if name=='cov1':
        args[-1]='19'
    elif name=='mut2':
        env['CAMPAIGN']=str(len((build/'changes.tsv').read_text().splitlines()))
    else:
        env['SECONDS_LIMIT']=str(max(0.001,deadline-time.monotonic()))
    out = build/('mutations.tsv' if name=='mut2' else name+'.txt')
    with out.open('w') as stream:
        sp.run(args,env=env,stdout=stream,check=True)
    if name!='mut2':
        print(name,out.read_text().strip(),flush=True)

with ThreadPoolExecutor(max_workers=3) as pool:
    list(pool.map(simulate, ('mut2','cov1','fast2','real1','alt2')))
python('report.py')
