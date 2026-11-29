#!/usr/bin/env python3
"""Bounded static media planner and deploy helper. No implicit publication."""
import argparse
import hashlib
import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
ORIGIN='https://valentine-site-media.pages.dev/'
PROJECT='valentine-site-media'
THRESHOLD=5_000_000
MAX_FILE=25*1024*1024
MAX_FILES=20_000
MAX_NEW_BYTES=150_000_000
MAX_STAGE_BYTES=500_000_000
MEDIA_EXT={'.mp4','.webm','.mov','.jpg','.jpeg','.png','.webp','.avif','.gif','.svg','.glb','.gltf','.bin','.mp3','.wav','.ogg','.woff','.woff2','.ktx2','.hdr'}
def require(ok,msg):
    if not ok: raise ValueError(msg)
def safe_path(s):
    p=PurePosixPath(s)
    require(s and not p.is_absolute() and '..' not in p.parts and all(re.fullmatch(r'[A-Za-z0-9_.-]+',part) for part in p.parts) and not any(x.startswith('.') for x in p.parts),'Unsafe media path: '+s)
    return p.as_posix()
def read(p):return json.loads(Path(p).read_text())
def write(p,obj):Path(p).write_text(json.dumps(obj,indent=2,sort_keys=True)+'\n')
def meta(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return {'bytes':Path(p).stat().st_size,'sha256':h.hexdigest()}
def same(p,m):
    return p.is_file() and meta(p)=={k:m[k] for k in ('bytes','sha256')}
def check_record(m):
    require(isinstance(m.get('bytes'),int) and 0<=m['bytes']<=MAX_FILE and re.fullmatch('[a-f0-9]{64}',m.get('sha256','')),'Invalid asset metadata')
def origin_path(url):
    require(url.startswith(ORIGIN),'Unexpected media origin')
    return safe_path(url[len(ORIGIN):])
def registry(root=ROOT):
    """Derive index from authoritative per-site manifests; no duplicate editable registry."""
    records={}
    remote={}
    def add_remote(path,m):
        path=safe_path(path);check_record(m)
        v={k:m[k] for k in ('bytes','sha256')}
        require(path not in remote or remote[path]==v,'Conflicting origin path '+path)
        remote[path]=v
    for path,m in read(HERE/'origin-support.json').items():add_remote(path,m)
    for ns in ('labs','patterns','directions'):
        for f in sorted((root/ns).glob('*/manifest.json')):
            raw=read(f);site=f.parent.relative_to(root).as_posix()
            assets=raw.get('media',raw)
            if not isinstance(assets,dict):continue
            for name,m in assets.items():
                if not isinstance(m,dict) or m.get('hosting') not in ('github-pages','cloudflare-pages-static'):continue
                safe_path(name);check_record(m)
                key=site+'/'+name
                records[key]=dict(m,site=site,asset=name)
                if m['hosting']=='cloudflare-pages-static':
                    add_remote(origin_path(m['url']),m)
                else:
                    require(m['bytes']<=THRESHOLD,'Oversize local runtime: '+key)
                    require(same(f.parent/safe_path(m.get('path',name)),m),'Local asset checksum mismatch: '+key)
    require(len(remote)<=MAX_FILES,'Too many origin files')
    require(sum(m['bytes'] for m in remote.values())<=MAX_STAGE_BYTES,'Staging budget exceeded')
    return {'assets':records,'origin':remote}
def plan(site,source,provenance,permission_reference,root=ROOT):
    require(re.fullmatch(r'(labs|patterns|directions)/[a-z0-9][a-z0-9-]*',site),'Invalid canonical site')
    require(provenance.strip() and permission_reference.strip(),'Explicit provenance and permission reference required')
    source=Path(source);require(source.is_dir(),'Source media directory missing')
    reg=registry(root);slug=site.split('/')[-1]
    known={(m['sha256'],Path(k).suffix.lower()):k for k,m in reg['origin'].items()}
    assets={};new_bytes=0
    for f in sorted(source.rglob('*')):
        require(not f.is_symlink(),'Symlinks forbidden')
        if not f.is_file():continue
        name=safe_path(f.relative_to(source).as_posix())
        require(f.suffix.lower() in MEDIA_EXT,'Not an allowed runtime media file: '+name)
        m=meta(f);check_record(m);key='media/'+name
        if m['bytes']>THRESHOLD:
            identity=(m['sha256'],f.suffix.lower())
            target=known.get(identity)
            if target is None:
                target=slug+'/'+m['sha256'][:12]+'/'+f.name
                known[identity]=target;new_bytes+=m['bytes']
            m.update(hosting='cloudflare-pages-static',url=ORIGIN+target)
        else:m.update(hosting='github-pages',path=key)
        assets[key]=m
    require(assets and len(assets)<=MAX_FILES,'Empty or oversized plan')
    require(sum(m['bytes'] for m in assets.values())<=MAX_NEW_BYTES and new_bytes<=MAX_NEW_BYTES,'Media plan exceeds bounded upload budget')
    return {'site':site,'provenance':provenance,'permission_reference':permission_reference,'media':assets,'new_origin_bytes':new_bytes,'total_bytes':sum(m['bytes'] for m in assets.values())}
def fetch(path,m,dest):
    require(not dest.exists(),'Refusing overwrite')
    dest.parent.mkdir(parents=True,exist_ok=True)
    try:
        subprocess.run(['curl','-fsS','--proto','=https','--connect-timeout','8','--max-time','45','--max-filesize',str(m['bytes']),ORIGIN+safe_path(path),'-o',str(dest)],check=True,timeout=50)
        require(same(dest,m),'Readback mismatch: '+path)
    except BaseException:
        dest.unlink(missing_ok=True);raise
def prepare(p,source,out,cache=None,root=ROOT):
    """Build isolated site media and complete origin tree; does not mutate repo or cloud."""
    require(re.fullmatch(r'(labs|patterns|directions)/[a-z0-9][a-z0-9-]*',p['site']),'Invalid site')
    require(bool(p['provenance'].strip() and p['permission_reference'].strip()),'Permission evidence missing')
    out=Path(out);require(not out.exists(),'Output already exists')
    reg=registry(root);origin=dict(reg['origin']);incoming={}
    source=Path(source).resolve()
    for name,m in p['media'].items():
        require(name.startswith('media/'),'Invalid media key');safe_path(name);check_record(m)
        src=source/name[6:];require(src.resolve().is_relative_to(source) and not src.is_symlink() and same(src,m),'Source changed: '+name)
        require(src.suffix.lower() in MEDIA_EXT,'Invalid media extension')
        expected='cloudflare-pages-static' if m['bytes']>THRESHOLD else 'github-pages'
        require(m['hosting']==expected,'Incorrect hosting: '+name)
        if expected=='cloudflare-pages-static':
            k=origin_path(m['url']);v={x:m[x] for x in ('bytes','sha256')}
            require(k not in origin or origin[k]==v,'Existing immutable path collision')
            require(k in origin or k==p['site'].split('/')[-1]+'/'+m['sha256'][:12]+'/'+src.name,'Noncanonical new origin path')
            origin[k]=v;incoming[k]=src
        else:require(m['path']==name,'Incorrect local path')
    require(len(p['media'])<=MAX_FILES and sum(m['bytes'] for m in p['media'].values())<=MAX_NEW_BYTES,'Plan over budget')
    require(len(origin)<=MAX_FILES and sum(m['bytes'] for m in origin.values())<=MAX_STAGE_BYTES,'Origin tree over budget')
    out.mkdir(parents=True);staging=out/'origin';staging.mkdir();site=out/'site';site.mkdir()
    for path,m in origin.items():
        target=staging/path
        local=incoming.get(path)
        if local is None and cache is not None and same(Path(cache)/path,m):local=Path(cache)/path
        if local is not None:
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(local,target)
        else:fetch(path,m,target)
        require(same(target,m),'Staging SHA mismatch '+path)
    shutil.copy2(HERE/'_headers',staging/'_headers')
    mapping={}
    for name,m in p['media'].items():
        if m['hosting']=='github-pages':
            dest=site/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source/name[6:],dest)
        else:mapping[name]=m['url']
    write(site/'manifest.json',p)
    (site/'media-map.js').write_text('const SITE_MEDIA_MAP = '+json.dumps(mapping,sort_keys=True)+';\nconst mediaURL = path => SITE_MEDIA_MAP[path] || path;\n')
    write(out/'origin-manifest.json',origin)
    write(out/'base-origin.json',reg['origin'])
    return {'files':len(origin),'bytes':sum(m['bytes'] for m in origin.values()),'new_files':len(set(origin)-set(reg['origin']))}
def verify_stage(out,root=ROOT):
    out=Path(out);expected=read(out/'origin-manifest.json');base=registry(root)['origin']
    require(base==read(out/'base-origin.json'),'Registry changed; rebuild staging')
    require(all(expected.get(k)==v for k,v in base.items()),'Existing asset removed or changed')
    require(len(expected)<=MAX_FILES and sum(m['bytes'] for m in expected.values())<=MAX_STAGE_BYTES,'Stage over budget')
    p=read(out/'site/manifest.json')
    require(p.get('provenance','').strip() and p.get('permission_reference','').strip(),'Permission reference missing')
    additions={}
    for name,m in p['media'].items():
        safe_path(name);check_record(m)
        if m['hosting']=='cloudflare-pages-static':
            k=origin_path(m['url']);v={x:m[x] for x in ('bytes','sha256')}
            require(k not in base or base[k]==v,'Immutable conflict')
            additions[k]=v
    require(expected==dict(base,**additions),'Stage not represented by site manifest')
    stage=out/'origin'
    require(not any(f.is_symlink() for f in stage.rglob('*')),'Staging symlink')
    actual={f.relative_to(stage).as_posix() for f in stage.rglob('*') if f.is_file()}
    require(actual==set(expected)|{'_headers'},'Unexpected or missing stage files')
    require((stage/'_headers').read_bytes()==(HERE/'_headers').read_bytes(),'Headers changed')
    for k,m in expected.items():
        safe_path(k);check_record(m);require(same(stage/k,m),'Stage checksum mismatch '+k)
    return expected
def audit_live(reg):
    with tempfile.TemporaryDirectory() as tmp:
        for path,m in reg.items():
            dest=Path(tmp)/'asset';fetch(path,m,dest);dest.unlink()
    return len(reg)
def current_deployment():
    raw=subprocess.check_output(['wrangler','pages','deployment','list','--project-name',PROJECT,'--environment','production','--json'],timeout=30,text=True)
    rows=json.loads(raw)
    require(bool(rows),'Production deployment unknown')
    return rows[0]['Id']
def deploy(out,execute=False):
    expected=verify_stage(out)
    base=read(Path(out)/'base-origin.json')
    if not execute:return {'status':'DRY_RUN','files':len(expected),'new_files':len(set(expected)-set(base))}
    require(bool(os.environ.get('CLOUDFLARE_ACCOUNT_ID')),'Explicit account required')
    require(os.environ.get('SITE_MEDIA_PUBLISH_APPROVED')=='YES','Explicit publish approval required')
    if expected==base:return {'status':'NO_UPLOAD_NEEDED','files':audit_live(expected)}
    # Fence the actual production deployment against the canonical recorded revision.
    # A failed GitHub update after upload blocks the next write rather than deleting assets.
    with open('/tmp/valentine-site-media-deploy.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        require(current_deployment()==read(HERE/'production-deployment.json')['id'],'Cloudflare deployment changed; reconcile manifest before publishing')
        subprocess.run(['wrangler','pages','deploy',str(Path(out)/'origin'),'--project-name',PROJECT,'--branch','main'],check=True,timeout=180)
        return {'status':'READBACK_PASS','files':audit_live(expected),'deployment_id':current_deployment()}

def main():
    a=argparse.ArgumentParser(description=__doc__);sub=a.add_subparsers(dest='cmd',required=True)
    s=sub.add_parser('audit');s.add_argument('--live',action='store_true')
    s=sub.add_parser('plan');s.add_argument('--site',required=True);s.add_argument('--source',required=True);s.add_argument('--provenance',required=True);s.add_argument('--permission-reference',required=True);s.add_argument('--output',required=True)
    s=sub.add_parser('prepare');s.add_argument('--plan',required=True);s.add_argument('--source',required=True);s.add_argument('--output',required=True);s.add_argument('--cache')
    s=sub.add_parser('deploy');s.add_argument('--stage',required=True);s.add_argument('--execute',action='store_true')
    q=a.parse_args()
    if q.cmd=='audit':
        r=registry();print(json.dumps({'assets':len(r['assets']),'origin_files':len(r['origin']),'live_verified':audit_live(r['origin']) if q.live else None}))
    elif q.cmd=='plan':
        p=plan(q.site,q.source,q.provenance,q.permission_reference);write(q.output,p);print(json.dumps({k:v for k,v in p.items() if k!='media'}))
    elif q.cmd=='prepare':print(json.dumps(prepare(read(q.plan),q.source,q.output,q.cache)))
    else:print(json.dumps(deploy(q.stage,q.execute)))
if __name__=='__main__':main()
