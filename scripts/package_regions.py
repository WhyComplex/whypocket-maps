"""Experimental package partitioning; never publish without route validation."""
import hashlib
import json
import math
import pathlib
import sqlite3
import tarfile
import sys
import shutil

source = pathlib.Path(sys.argv[1])
dest = pathlib.Path(sys.argv[2])
dest.mkdir(parents=True, exist_ok=True)
# Valhalla local-level grid: quarter-degree cells, globally aligned.
STEP = .25
def cells(w,s,e,n):
    for y in range(max(0,math.floor((s+90)/STEP)), min(720,math.ceil((n+90)/STEP))):
        for x in range(max(0,math.floor((w+180)/STEP)), min(1440,math.ceil((e+180)/STEP))):
            yield x,y
def bounds(x,y):
    return [x*STEP-180,y*STEP-90,(x+1)*STEP-180,(y+1)*STEP-90]
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
db=sqlite3.connect(source/'map.mbtiles')
metadata=dict(db.execute('SELECT name,value FROM metadata'))
w,s,e,n=map(float,metadata['bounds'].split(','))
active=set(cells(w,s,e,n))
# Keep low zoom overview and coarse routing levels shared, avoiding duplication.
root=dest/'shared'
root.mkdir(exist_ok=True)
def package(k):
    return root if k is None else dest/f'{k[0]}-{k[1]}'
def openmap(k):
    p=package(k); p.mkdir(exist_ok=True)
    conn=sqlite3.connect(p/'map.mbtiles')
    conn.executescript('CREATE TABLE metadata(name TEXT,value TEXT); CREATE TABLE tiles(zoom_level INTEGER,tile_column INTEGER,tile_row INTEGER,tile_data BLOB); CREATE UNIQUE INDEX tile_index ON tiles(zoom_level,tile_column,tile_row);')
    m=dict(metadata)
    if k is not None:
        m['bounds']=','.join(map(str,bounds(*k)))
        m.pop('center',None)
    conn.executemany('INSERT INTO metadata VALUES (?,?)',m.items())
    return conn
maps={None:openmap(None)}
def lat(y,n): return math.degrees(math.atan(math.sinh(math.pi*(1-2*y/n))))
for z,x,y,blob in db.execute('SELECT zoom_level,tile_column,tile_row,tile_data FROM tiles'):
    if z<=8: targets=[None]
    else:
        n=2**z; t=n-1-y
        targets=active.intersection(cells(x/n*360-180,lat(t+1,n),(x+1)/n*360-180,lat(t,n)))
    for k in targets:
        if k not in maps: maps[k]=openmap(k)
        maps[k].execute('INSERT INTO tiles VALUES (?,?,?,?)',(z,x,y,blob))
for conn in maps.values():
    conn.commit()
    assert conn.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    conn.close()
db.close()
routing_count=0
with tarfile.open(source/'routing.tar.gz','r:gz') as tar:
    for m in tar:
        p=pathlib.PurePosixPath(m.name)
        if not m.isfile() or p.suffix!='.gph': continue
        parts=[v for v in p.parts if v!='.']
        if any(not v.isdigit() for v in parts[:-1]) or not parts[-1][:-4].isdigit():
            raise ValueError(f'Unexpected tile path: {p}')
        level=int(parts[0])
        if level not in (0,1,2): raise ValueError(f'Unexpected level {level}')
        idx=int(''.join(parts[1:])[:-4])
        k=None if level<2 else (idx%1440,idx//1440)
        if k is not None and not (0<=k[1]<720): raise ValueError(p)
        out=package(k)/'tiles'/pathlib.Path(*parts)
        out.parent.mkdir(parents=True,exist_ok=True)
        with tar.extractfile(m) as inp, out.open('wb') as f: shutil.copyfileobj(inp,f)
        routing_count+=1
assert routing_count>0
index={'schema':1,'experimental':True,'routing_validated':False,'grid_degrees':STEP,'source_sha256':(source/'SOURCE-SHA256.txt').read_text().split()[0],'packages':[]}
for p in sorted(dest.iterdir()):
    if not p.is_dir(): continue
    shutil.copy(source/'ATTRIBUTION.txt',p)
    archive=dest/(p.name+'.tar.gz')
    with tarfile.open(archive,'w:gz') as t: t.add(p,arcname='.')
    item={'id':p.name,'file':archive.name,'bytes':archive.stat().st_size,'sha256':digest(archive),'requires':[] if p==root else ['shared']}
    if p!=root: item['bounds']=bounds(*map(int,p.name.split('-')))
    index['packages'].append(item)
    shutil.rmtree(p)
(dest/'index.json').write_text(json.dumps(index,indent=2)+'\n')
print(f"{len(index['packages'])} packages; {routing_count} routing tiles")
