"""One selected edit at a time. Never modify production RTL."""
import os
import re
from pathlib import Path
src = Path('../../src')
dest = Path('build/mutants')
dest.mkdir(parents=True, exist_ok=True)
manifest = []
assign = re.compile(r'^(\s*(?:assign\s+)?([\w.]+(?:\[[^;]+?\])*)\s+(?:<=|=)\s+)([^;]+);')
branch = re.compile(r'^(\s*(?:end else )?if \()(.+)(\) begin\s*$)')
# Include the configuration and SRAM simulation models. Exclude pad wrappers outside core.
for name in (src/'files.f').read_text().splitlines():
    path = dest/name
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = (src/name).read_text().splitlines(True)
    single = None
    edits = []
    reset = False
    for i, line in enumerate(lines):
        if name in ('quartet_pkg.sv','reset_sync.sv','input_sync.sv','tt_um_javolledo_quartet.sv'):
            continue
        if 'if (!rst_n) begin' in line:
            reset = True
            continue
        if 'end else' in line:
            reset = False
        if 'unused' in line or 'assign re ' in line:
            continue
        if ': g_one' in line:
            single = len(line)-len(line.lstrip())
            continue
        if single is not None:
            if line.strip() == 'end' and len(line)-len(line.lstrip()) == single:
                single = None
            continue
        b = branch.match(line)
        if b and len(b[1].strip()) and len(line)-len(line.lstrip()) >= 6 and not re.search(r'\b[A-Z_]{2,}\b|\b[ekhij] [!=<>]', b[2]):
            if 'always_' in ''.join(lines[:i]) and ' : ' not in line:
                edits.append((i,b.span(2),b[2],'!('+b[2]+')','condition'))
            continue
        m = assign.match(line)
        if not m or ('assign ' not in line and ' <= ' not in line):
            continue
        lhs, rhs = m[2], m[3]
        if lhs in ('state_q','sig_kind_o','cnt_bit_q_unused') or 'quartet_pkg::' in rhs and '?' in rhs:
            continue
        if reset and '<=' in line:
            if lhs in ('time_q','high_late_q','lag1_q','lag2_q','lag3_q','cnt_rx_clk_q'):
                edits.append((i,m.span(3),rhs,lhs,'omit reset'))
            continue
        if rhs.startswith("'") or lhs.startswith('unused'):
            continue
        alt = None
        for op, new in [(' == ',' != '),(' != ',' == '),(' && ',' || '),(' || ',' && '),(' ^ ',' | '),(' + ',' - ')]:
            if op in rhs and '[' not in rhs.split(op)[0].split(']')[-1] and '+:' not in rhs:
                alt = rhs.replace(op,new,1)
                break
        if "2'b01" in rhs:
            alt = rhs.replace("2'b01", "2'b10")
        if alt is None:
            alt = '~('+rhs+')'
        edits.append((i,m.span(3),rhs,alt,'invert' if alt.startswith('~(') else 'constant' if "2'b01" in rhs else 'operator'))
    # Sample across each file, in source order. Each generated assignment is one source site.
    n = min(len(edits), int(os.getenv('SITES', 15)))       # SITES=999 takes them all
    for k in range(n):
        i,(lo,hi),old,new,kind = edits[round(k*(len(edits)-1)/max(1,n-1))]
        idx = len(manifest)+1
        manifest.append(f'{idx}\t{name}:{i+1}\t{kind}\t{old}\t{new}')
        lines[i] = lines[i][:lo]+f"((core.fault_i == 10'd{idx}) ? ({new}) : ({old}))"+lines[i][hi:]
    if name == 'core.sv':
        i = next(i for i,s in enumerate(lines) if 'input  logic' in s and ' clk,' in s)
        lines.insert(i,'   input logic [9:0] fault_i,\n')
    path.write_text(''.join(lines))
assert 200 <= len(manifest) < 1024
(dest/'files.f').write_text((src/'files.f').read_text())
Path('build/changes.tsv').write_text('\n'.join(manifest)+'\n')
print(len(manifest), 'mutations')
omitted = [r.split('\t')[0] for r in manifest if '\tomit reset\t' in r]
(dest/'reset.h').write_text('return ' + ' || '.join('fault=='+i for i in ['0']+omitted) + ';\n')
