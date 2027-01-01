"""picture.py <run folder> <out.png>: the placed cells in the colour of their block, drawn with KLayout.
Run it with phys/tools/venv-tt/bin/python."""
import io, re, glob, statistics as st
import klayout.db as db, klayout.lay as lay
from PIL import Image
import sys
from blocks import FINAL, lab, size
out=sys.argv[2]
d=open(glob.glob(FINAL+'/def/*.def')[0]).read()
COL={'c0.core':'#3b6fb6','c0.lu0':'#7fc4e8','c0.lu1':'#1b3f78','c1.core':'#d9772b','c1.lu0':'#f4bf5f','c1.lu1':'#9c3d16','host':'#c2307a','pins':'#3a9a5b','common':'#6b6b6b','mem0':'#dfe9f5','mem1':'#fae8d8','edge':'#222222','cover':'#ffffff','text':'#111111'}
ly=db.Layout(); ly.dbu=0.001; top=ly.create_cell('quartet'); num={k:ly.layer(i+1,0) for i,k in enumerate(COL)}
sh={k:top.shapes(num[k]) for k in COL}; cen={}
for n,m,x,y in re.findall(r'^\s*- (\S+) (\S+) .*?(?:PLACED|FIXED) \( (\d+) (\d+) \)',d[d.index('\nCOMPONENTS'):d.index('END COMPONENTS')],re.M):
    n=n.replace('\\',''); b=lab.get(n)
    if b in COL:
        x,y=int(x)/1000,int(y)/1000; w,h=size[m]; sh[b].insert(db.DBox(x,y,x+w,y+h)); cen.setdefault(b,[]).append((x+w/2,y+h/2))
W,H=1724.16,710.64
def text(s,cx,cy,mag,box=True):
    r=db.TextGenerator.default_generator().text(s,0.001,mag); bb=r.bbox().to_dtype(0.001)
    r.move(db.Vector(int((cx-bb.center().x)*1000),int((cy-bb.center().y)*1000)))
    if box: bb=r.bbox().to_dtype(0.001).enlarged(7,7); sh['cover'].insert(bb)
    for p in r.each(): sh['text'].insert(p)
for n,m,x,y in re.findall(r'^\s*- (\S+) (RM_\S+) .*?FIXED \( (\d+) (\d+) \)',d,re.M):
    c=re.search(r'\[(\d)',n)[1]; x,y=int(x)/1000,int(y)/1000; w,h=size[m]
    sh['mem'+c].insert(db.DBox(x,y,x+w,y+h)); sh['edge'].insert(db.DPath([db.DPoint(x,y),db.DPoint(x+w,y),db.DPoint(x+w,y+h),db.DPoint(x,y+h),db.DPoint(x,y)],2))
    k='PROGRAM' if 'prog' in n else 'DATA'
    text(k,x+w/2,y+h/2+45,42,False); text('MEMORY',x+w/2,y+h/2,42,False); text('CLUSTER '+c,x+w/2,y+h/2-45,42,False)
NAME={'c0.core':'CLUSTER 0: THREADS','c0.lu0':'CLUSTER 0: LINE UNIT 0','c0.lu1':'CLUSTER 0: LINE UNIT 1','c1.core':'CLUSTER 1: THREADS','c1.lu0':'CLUSTER 1: LINE UNIT 0','c1.lu1':'CLUSTER 1: LINE UNIT 1','host':'HOST','pins':'PINS'}
for b,s in NAME.items():
    cx,cy=st.median(p[0] for p in cen[b]),st.median(p[1] for p in cen[b]); text(s,min(max(cx,len(s)*9+10),W-len(s)*9-10),cy,24)
sh['edge'].insert(db.DPath([db.DPoint(0,0),db.DPoint(W,0),db.DPoint(W,H),db.DPoint(0,H),db.DPoint(0,0)],2))
v=lay.LayoutView(); v.set_config('background-color','#ffffff'); v.set_config('grid-visible','false'); v.set_config('text-visible','false'); v.show_layout(ly,False); v.max_hier(); v.clear_layers()
for k,c in COL.items():
    p=lay.LayerPropertiesNode(); p.source_layer=ly.get_info(num[k]).layer; p.source_datatype=0; c=int(c[1:],16); p.fill_color=p.frame_color=c; p.dither_pattern=0; p.width=0 if k not in('text',) else 1; v.insert_layer(v.end_layers(),p)
px=v.get_pixels_with_options(1800,int(1800*H/W)+1,0,2,0,db.DBox(-4,-4,W+4,H+4)); im=Image.open(io.BytesIO(px.to_png_data())).convert('RGB').quantize(64,dither=0); im.save(out,optimize=True)
