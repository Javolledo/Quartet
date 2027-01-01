"""blocks.py <run folder> [blocks.json]: area by block. It gives each cell of the flat netlist a block of the RTL.
A register belongs to the block in the name of its output. A gate takes the name of its output if it kept one;
if not, the block of most of what it drives, and then of what drives it."""
import collections, glob, json, os, re, sys
TOOLS=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),'tools')
RUN=sys.argv[1]; FINAL=os.path.join(RUN,'runs/wokwi/final')
t=open(glob.glob(FINAL+'/nl/*.nl.v')[0]).read()
OUT={'X','Y','Q','Q_N','L_LO','L_HI'}
def block(n):
    if re.search(r'\.(time_i|high_late_i)\b',n): return 'common'     # names of the cluster, registers of the time base
    if re.search(r'\]\.cluster_req\b',n): return 'host'
    n=re.sub(r'g_cluster\[(\d)\]\.in_open',lambda m:f'g_cluster[{1-int(m[1])}].open',n)
    m=re.search(r'g_cluster\[(\d)\]',n)
    if m:
        u=re.search(r'g_lu\[(\d)\]',n)
        if 'u_macro' in n: return f'c{m[1]}.mem.'+('prog' if 'prog' in n else 'data')
        return f'c{m[1]}.lu{u[1]}' if u else f'c{m[1]}.core'
    if 'u_host' in n: return 'host'
    if 'u_pins' in n or 'pin_sync' in n or 'u_input_sync' in n: return 'pins'
    if 'timebase' in n or 'u_reset' in n: return 'common'
inst={};drv={};loads=collections.defaultdict(list)
for m,i,c in re.findall(r'^ ((?:sg13cmos5l|RM)_\w+) (\\\S+ |\S+) \((.*?)\);',t,re.M|re.S):
    i=i.strip().lstrip('\\'); p=[(a,b.strip().lstrip('\\')) for a,b in re.findall(r'\.(\S+?)\s*\((.*?)\)(?:,|\s*$)',c,re.S)]
    inst[i]=(m,p)
    for a,b in p:
        for n in ([b] if not b.startswith('{') else re.findall(r'[^\s,{}]+',b)):
            if a in OUT or 'DOUT' in a: drv[n]=i
            else: loads[n].append(i)
lab={}
for i,(m,p) in inst.items():
    s=m.split('_',1)[1]
    if m.startswith('RM_'): lab[i]=block(i); continue
    if re.match(r'(fill|decap)',s): lab[i]='fill'; continue
    if 'antenna' in s: lab[i]='antenna'; continue
    o=[b for a,b in p if a in OUT]
    if i.startswith(('clkbuf','clkload','delaybuf')) or any(n.startswith('clknet') for n in o): lab[i]='clock'; continue
    for n in o:
        b=block(n) or block(i)
        if b: lab[i]=b; break
for turn in range(60):
    new={}
    for i,(m,p) in inst.items():
        if i in lab: continue
        v=collections.Counter(lab[x] for a,b in p if a in OUT for x in loads[b] if x in lab and lab[x]!='clock')
        if v: new[i]=v.most_common(1)[0][0]
    if not new: break
    lab.update(new)
for turn in range(60):
    new={}
    for i,(m,p) in inst.items():
        if i in lab: continue
        v=collections.Counter(lab[drv[b]] for a,b in p if a not in OUT and b in drv and drv[b] in lab and lab[drv[b]]!='clock')
        if v: new[i]=v.most_common(1)[0][0]
    if not new: break
    lab.update(new)
for i in inst: lab.setdefault(i,'common')
size={}
for lef in glob.glob(TOOLS+'/pdk/ihp-sg13cmos5l/libs.ref/*/lef/*.lef'):
    size.update({m:(float(x),float(y)) for m,x,y in re.findall(r'^MACRO (\S+).*?SIZE\s+([\d.]+)\s+BY\s+([\d.]+)',open(lef).read(),re.M|re.S)})
if __name__=='__main__':
    A=collections.Counter();N=collections.Counter();F=collections.Counter();L=collections.Counter()
    for i,b in lab.items():
        m=inst[i][0];A[b]+=size[m][0]*size[m][1];N[b]+=1;F[b]+='dfrb' in m;L[b]+='_dl' in m and 'dlygate' not in m
    for b in sorted(A): print(f'{b:14s}{A[b]:10,.0f} um2 {N[b]:6d} cells {F[b]:5d} FF {L[b]:5d} latches')
    print('without fill', round(sum(A[b] for b in A if b!='fill')))
    if len(sys.argv)>2: json.dump(lab,open(sys.argv[2],'w'))
