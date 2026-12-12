"""Independent affine-brick face integration of archived CalculiX decks. No scorer imports."""
from collections import defaultdict
from pathlib import Path
from hashlib import sha256
from math import dist,fsum
import json,subprocess
root=Path(__file__).resolve().parent/'starter-ab2362/product-session'
if not __debug__: raise RuntimeError('assertions required')
def sections(text):
 d=defaultdict(list); k=''
 for line in text.splitlines():
  l=line.strip()
  if l.startswith('**') or not l: continue
  if l.startswith('*'): k=l.upper()
  else: d[k].append(l)
 return d
def calc(case,h):
 state=json.loads((root/(case+'-terminal.json')).read_bytes());a,=state['wide_beam']['attempts'];assert a['selected_mm']==a['measured_mm']==h
 p=root/'engineering/wide-beam-study/archive'/a['attempt_id'];files=[p/n for n in ['reference-2-mesh.inp','reference-2.inp','reference-2.dat','receipt.json']];mesh,deck,dat,r=[f.read_text() for f in files]; r=json.loads(r)['reference'][-1];
 pin=a['archive_manifest_sha256'];manifest=(p/'manifest.json').read_bytes();assert sha256(manifest).hexdigest()==pin
 indexed=json.loads(manifest);assert indexed['location']==a['attempt_id']
 for item in indexed['files']:
  assert Path(item['path']).name==item['path'];data=(p/item['path']).read_bytes();assert len(data)==item['bytes'] and sha256(data).hexdigest()==item['sha256']
 assert sha256((p/'candidate.step').read_bytes()).hexdigest()==a['step_sha256']
 for f,key in zip(files[:3],['mesh_artifact','artifact','nodal_output']):assert r[key]==dict(path=f.name,sha256=sha256(f.read_bytes()).hexdigest())
 mesh=sections(mesh);deck=sections(deck);assert deck['*INCLUDE,INPUT=REFERENCE-2-MESH.INP']==[] and '*INCLUDE,INPUT=REFERENCE-2-MESH.INP' in files[1].read_text().upper();assert deck['*BOUNDARY']==['CLAMP,1,3,0'];assert not any(k.startswith(('*DLOAD','*DSLOAD','*CLOAD,')) for k in deck);xyz={};weights=defaultdict(float);faces=set();terms=[]
 for line in mesh['*NODE']:
  i,*v=line.split(',');xyz[int(i)]=tuple(map(float,v))
 tip={i for i,(x,y,z) in xyz.items() if abs(x-100)<1e-7};clamp={i for i,(x,y,z) in xyz.items() if abs(x)<1e-7}
 for ids in (tip,clamp):
  for axis,end in [(1,20),(2,h)]:assert abs(min(xyz[i][axis] for i in ids))<1e-6 and abs(max(xyz[i][axis] for i in ids)-end)<1e-6
 ek,=[k for k in mesh if k.startswith('*ELEMENT')];assert 'TYPE=C3D20' in [t.strip() for t in ek.split(',')]
 for line in mesh[ek]:
  terms.extend(int(v) for v in line.split(',') if v.strip());
  if len(terms)<21:continue
  assert len(terms)==21; c=set(terms[1:9])&tip;m=set(terms[9:])&tip;terms=[]
  if not c:continue
  assert len(c)==len(m)==4 and frozenset(c) not in faces;faces.add(frozenset(c)); yy=[xyz[i][1] for i in c];zz=[xyz[i][2] for i in c];y,Y=min(yy),max(yy);z,Z=min(zz),max(zz);a=(Y-y)*(Z-z);assert a>0
  for ids,targets in [(c,[(y,z),(Y,z),(y,Z),(Y,Z)]),(m,[((y+Y)/2,z),((y+Y)/2,Z),(y,(z+Z)/2),(Y,(z+Z)/2)])]:
   assert all(sum(dist(xyz[i][1:],t)<1e-6 for i in ids)==1 for t in targets)
  for i in c:weights[i]-=a/12
  for i in m:weights[i]+=a/3
 assert not terms and set(weights)==tip
 rows=defaultdict(dict);k=''
 for line in dat.splitlines():
  s=line.split()
  if not s:continue
  if not s[0].isdigit():k=(s[0],s[s.index('set')+1]);continue
  i=int(s[0]);assert i not in rows[k];rows[k][i]=tuple(map(float,s[1:]))
 u=rows['displacements','TIP'];rf=rows['forces','CLAMP'];assert set(u)==tip and set(rf)==clamp
 load=defaultdict(lambda:[0.,0.,0.]);
 for line in deck['*CLOAD']:
  i,j,v=line.split(',');load[int(i)][int(j)-1]+=float(v)
 assert set(load)<=tip
 def wrench(f):
  t=[]
  for i,(a,b,c) in f.items():
   x,y,z=xyz[i];y-=10;z-=h/2;t.append((a,b,c,y*c-z*b,z*a-x*c,x*b-y*a))
  return list(map(fsum,zip(*t)))
 W=wrench(load);R=wrench(rf);area=fsum(weights.values());mean=fsum(weights[i]*u[i][2] for i in tip)/area;e=r['equilibrium'];errors=[max(abs(a-b) for a,b in zip(got,want)) for got,want in [(W[:3],e['applied_force_n']),(W[3:],e['applied_clamp_moment_n_mm']),(R[:3],e['clamp_force_n']),(R[3:],e['clamp_moment_n_mm'])]];delta=mean-r['mean_tip_displacement_mm'];norm=[dist(W[i:i+3],[-v for v in R[i:i+3]])/s for i,s in [(0,50),(3,5000)]];ok=abs(area-20*h)<=1e-6 and abs(delta)<=1e-6 and all(a<=b for a,b in zip(errors,[1e-4,.01,1e-4,.01])) and max(norm)<=1e-4
 return dict(script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),manifest_ref=pin,dat_headers=[line.strip() for line in dat.splitlines() if line.strip() and not line.split()[0].isdigit()],control=case,scope='archived reference extraction',hashes={f.name:sha256(f.read_bytes()).hexdigest() for f in files},area_mm2=area,tip_faces=len(faces),tip_nodes=len(tip),mean_mm=mean,delta_mm=delta,applied_N_Nmm=W,clamp_N_Nmm=R,receipt_vector_max_deltas=errors,normalized_residuals=norm,passed=ok)
if __name__=='__main__':
 out=[calc(c,h) for c,h in [('resumed8',8),('edit-6',6),('edit-7.25',7.25),('edit-6.56162',6.56162)]];print(json.dumps(out,indent=2));raise SystemExit(not all(r['passed'] for r in out))
