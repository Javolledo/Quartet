"""Build only stale targets. No Python in the clock loop."""
import os
from pathlib import Path
import subprocess as sp
import sys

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
study = Path('../../prototype/fabric_study')
if stale(build/'functions.txt',['bits.py',*(study/'functions').glob('*.v'),*(study/'tools').glob('*.py')]):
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
        env = dict(os.environ,OPT='-O0' if variant=='cov1' else '-O3')
        sp.run(['./build.sh',variant[-1],variant[:-1]],env=env,check=True)
# One coordinator and five single-threaded simulators.
jobs = {}
try:
    for name in targets:
        env = dict(os.environ, SUITE='1', BINS=str(build/(name+'.bins')))
        args = [str(build/name/'Vcore'),'3','100000']
        if name=='cov1':
            args[-1]='19'
        elif name=='mut2':
            env['CAMPAIGN']=str(len((build/'changes.tsv').read_text().splitlines()))
        else:
            env['SECONDS_LIMIT']=str(60*minutes)
        out = build/('mutations.tsv' if name=='mut2' else name+'.txt')
        with out.open('w') as stream:
            jobs[name]=sp.Popen(args,env=env,stdout=stream)
    for name,job in jobs.items():
        if job.wait():
            raise SystemExit(name+' failed')
        if name!='mut2':
            print(name,(build/(name+'.txt')).read_text().strip(),flush=True)
finally:
    for job in jobs.values():
        if job.poll() is None:
            job.terminate()
            job.wait()
python('report.py')
