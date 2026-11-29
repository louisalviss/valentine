#!/usr/bin/env python3
"""Bounded browser smoke regression for hybrid sites and catalog routes.
Run on runner-vps1 with installed Playwright. No deploy or recurring tasks.
"""
import argparse,json,time
from pathlib import Path
from urllib.parse import urljoin,urlsplit
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[2]
SIZES=[(390,844),(768,1024),(1440,900)]
ORIGIN='https://valentine-site-media.pages.dev/'
def check(ok,why):
    if not ok:raise AssertionError(str(why))
def setup(b,w,h,blocked=False):
    p=b.new_page(viewport={'width':w,'height':h},device_scale_factor=1,has_touch=w<800)
    info={'errors':[],'http':[],'requests':[]}
    p.on('pageerror',lambda e:info['errors'].append(str(e)))
    p.on('response',lambda r:info['http'].append([r.status,r.url]) if r.status>=400 else None)
    p.on('request',lambda r:info['requests'].append(r.url))
    if blocked:p.route('**/*.mp4',lambda r:r.abort())
    p.set_default_timeout(6000)
    return p,info
def finish(p,info):
    check(not info['errors'],info['errors'])
    check(not info['http'],info['http'])
    check(p.evaluate('document.documentElement.scrollWidth <= innerWidth+1'),'horizontal overflow')
    check(not any('62-83-35-116.sslip.io' in x for x in info['requests']),'Unexpected VPS request')
def go(p,base,path):
    r=p.goto(urljoin(base,path),wait_until='domcontentloaded',timeout=12000)
    check(r and r.status==200,path)
def scroll(p,loc,q=0):
    loc.evaluate('(s,q)=>scrollTo(0,s.getBoundingClientRect().top+scrollY+q*Math.max(0,s.offsetHeight-innerHeight))',q)
def relats(b,base,w,h,blocked=False):
    p,i=setup(b,w,h,blocked)
    try:
        go(p,base,'labs/relats-cinematic-scroll/')
        p.wait_for_function('document.querySelector(".hero-poster img")?.naturalWidth>0')
        n=p.locator('main section,body>section').count()
        sections=p.locator('body>section')
        if not sections.count():sections=p.locator('section')
        samples=[]
        for k in range(sections.count()):
            sec=sections.nth(k)
            scroll(p,sec,.45)
            p.wait_for_timeout(160)
            # Ensure visible decoded images are not broken; lazy offscreen images are ignored.
            bad=p.evaluate("""()=>Array.from(document.images).filter(im=>{let r=im.getBoundingClientRect(),s=getComputedStyle(im);return r.width>10&&r.height>10&&r.top<innerHeight&&r.bottom>0&&s.display!=='none'&&s.visibility!=='hidden'&&im.complete&&!im.naturalWidth}).map(im=>im.src)""")
            check(not bad,bad)
        for k in range(2):
            sec=p.locator('.cine-scene').nth(k);times=[]
            for q in [.15,.8,.2]:
                scroll(p,sec,q)
                p.wait_for_function('(k)=>document.querySelectorAll(".cine-fallback")[k]?.naturalWidth>0',arg=k)
                if not blocked:
                    p.wait_for_function('(k)=>{let v=document.querySelectorAll(".cine-scene")[k].querySelector("video");return v.readyState>=2&&!v.seeking}',arg=k,timeout=8000)
                    p.wait_for_timeout(750)
                    times.append(sec.locator('video').evaluate('v=>v.currentTime'))
            if not blocked:check(times[0]<times[1] and times[2]<times[1],times)
            samples.append([round(x,2) for x in times])
        check('DEMO' in p.locator('.end').inner_text(),'Missing attribution')
        finish(p,i)
        if not blocked and w>1100:check(any(x.startswith(ORIGIN+'relats-cinematic-scroll/') for x in i['requests']),'Desktop CF video not requested')
        return {'site':'relats','size':[w,h],'blocked_mp4':blocked,'sections':sections.count(),'scrub':samples,'requests':len(i['requests']),'status':'PASS'}
    finally:p.close()
def atelier(b,base,w,h):
    p,i=setup(b,w,h)
    try:
        go(p,base,'labs/atelier-horology/')
        p.wait_for_function('window.EDITORIAL_STATE?.frames>5',timeout=15000)
        first=p.evaluate('window.EDITORIAL_STATE')
        check(first['mesh']==316,first)
        for q in [.25,.55,.8,.2]:
            p.evaluate('q=>scrollTo(0,(document.documentElement.scrollHeight-innerHeight)*q)',q)
            p.wait_for_timeout(500)
        state=p.evaluate('window.EDITORIAL_STATE')
        check(state['frames']>first['frames'] and state['phase']>0,state)
        glb=[x for x in i['requests'] if '.glb' in x]
        check(len(glb)==1 and glb[0].startswith(ORIGIN),glb)
        finish(p,i)
        return {'site':'atelier','size':[w,h],'mesh':state['mesh'],'phase':state['phase'],'status':'PASS'}
    finally:p.close()
def canary(b,base):
    p,i=setup(b,390,844)
    try:
        go(p,base,'labs/relats-cinematic-scroll/media-origin-test.html')
        p.wait_for_function('document.querySelector("#v")?.readyState>=2',timeout=10000)
        v=p.locator('#v')
        check(v.evaluate('v=>v.currentSrc').startswith(ORIGIN),'Canary media origin')
        check(v.evaluate('v=>v.duration')>8,'Wrong canary')
        for q in [75,20,90]:
            p.locator('#seek').evaluate('(s,q)=>{s.value=q;s.dispatchEvent(new Event("input"))}',q)
            p.wait_for_function('(q)=>{let v=document.querySelector("#v");return !v.seeking&&Math.abs(v.currentTime-v.duration*q/100)<.15}',arg=q)
        finish(p,i)
        return {'site':'media-canary','size':[390,844],'seek_cases':3,'status':'PASS'}
    finally:p.close()
def catalog(b,base):
    p,i=setup(b,390,844)
    try:
        go(p,base,'web-motion-library/')
        check(p.locator('#relats-cinematic-scroll').count()==1,'Missing Relats gallery entry')
        check(p.locator('a[href="../labs/atelier-horology/"]').count()>=1,'Missing Atelier gallery entry')
        entries=json.loads((ROOT/'web-motion-library/library.json').read_text())['patterns']
        for e in entries:
            url=urljoin(urljoin(base,'web-motion-library/'),e['live'])
            check(url.startswith(base),'Unexpected catalog origin')
            r=p.request.get(url,timeout=10000)
            check(r.status==200,(e['id'],r.status))
        return {'site':'catalog','pattern_routes':len(entries),'status':'PASS'}
    finally:p.close()
def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--base',default='https://louisalviss.github.io/valentine/')
    a.add_argument('--chromium',default='/usr/bin/chromium')
    a.add_argument('--output',type=Path)
    a.add_argument('--quick',action='store_true')
    a.add_argument('--suite',choices=['all','catalog','canary','relats','atelier','fallback'],default='all')
    a.add_argument('--viewport',choices=['390','768','1440'])
    x=a.parse_args()
    base=x.base.rstrip('/')+'/';u=urlsplit(base);check(u.scheme in ('http','https') and bool(u.hostname),'Invalid base')
    sizes=[SIZES[0],SIZES[-1]] if x.quick else SIZES
    if x.viewport:sizes=[s for s in SIZES if s[0]==int(x.viewport)]
    results=[]
    def summary(complete=False):
        return {'suite':x.suite,'complete':complete,'results':results,'pass':sum(r['status']=='PASS' for r in results),'fail':sum(r['status']=='FAIL' for r in results)}
    def save(complete=False):
        if x.output:
            x.output.parent.mkdir(parents=True,exist_ok=True)
            tmp=x.output.with_suffix(x.output.suffix+'.tmp')
            tmp.write_text(json.dumps(summary(complete),indent=2)+'\n')
            tmp.replace(x.output)
    def run(fn,*args):
        try:r=fn(*args)
        except Exception as e:r={'test':fn.__name__,'args':[v for v in args[1:] if isinstance(v,(str,int,bool))],'status':'FAIL','error':str(e)[:1000]}
        results.append(r);save();print(json.dumps(r),flush=True)
    save()
    with sync_playwright() as p:
        if x.suite!='atelier':
            b=p.webkit.launch()
            if x.suite in ('all','catalog'):run(catalog,b,base)
            if x.suite in ('all','canary'):run(canary,b,base)
            if x.suite in ('all','relats'):
                for w,h in sizes:run(relats,b,base,w,h)
            if x.suite in ('all','fallback'):run(relats,b,base,320,568,True)
            b.close()
        if x.suite in ('all','atelier'):
            b=p.chromium.launch(executable_path=x.chromium,args=['--no-sandbox','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader'])
            for w,h in sizes:run(atelier,b,base,w,h)
            b.close()
    save(True)
    print(json.dumps({k:v for k,v in summary(True).items() if k!='results'}),flush=True)
    raise SystemExit(bool(summary(True)['fail']))
if __name__=='__main__':main()
