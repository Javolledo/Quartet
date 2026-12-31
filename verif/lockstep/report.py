"""Summarize actual coverage points, counting each Verilator record once."""
from collections import Counter
from pathlib import Path
from statistics import median

build = Path('build')
bins = Counter()
for variant in ('real1','fast2','alt2'):
    for row in (build/f'{variant}.bins').read_text().splitlines():
        key, value = row.split()
        bins[key] += int(value)
(build/'bins.txt').write_text(''.join(f'{key} {count}\n' for key,count in bins.items()))
missing = [key for key, count in bins.items() if not count]
print(f'Functional {len(bins)-len(missing)}/{len(bins)}, including {sum(k.startswith("route.") for k in bins)} selectors')
if missing:
    print('Zero', *missing)
points, hits = Counter(), Counter()
with (build/'zeros.tsv').open('w') as stream:
    for row in (build/'coverage.dat').read_text().splitlines():
        if not row.startswith("C '"):
            continue
        data, n = row[3:].rsplit("' ",1)
        fields = dict(f.split('\x02',1) for f in data.split('\x01') if f)
        kind = fields['t']
        points[kind] += 1
        if int(n):
            hits[kind] += 1
        else:
            print(kind, fields['f'],fields['l'],fields['o'],fields['h'],sep='\t',file=stream)
for kind in sorted(points):         # recent versions of Verilator count branches as lines
    print(f'{kind} {hits[kind]}/{points[kind]} ({100*hits[kind]/points[kind]:.2f}%)')
changes = (build/'changes.tsv').read_text().splitlines()
rows = [s.split('\t') for s in (build/'mutations.tsv').read_text().splitlines()]
assert rows[0][-1]=='control' and len(rows)==len(changes)+1
assert all(int(row[0])==i for i,row in enumerate(rows))
kills = [int(row[3]) for row in rows[1:] if row[-1]!='survived']
print(f'Detected {len(kills)}/{len(changes)}, clocks to detection {min(kills)} min, {median(kills)} median, {max(kills)} max')
for row in rows[1:]:
    if row[-1]=='survived':
        print('Survivor', changes[int(row[0])-1])
