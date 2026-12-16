#!/usr/bin/env python3
"""Publish one validated diagnostic snapshot to a dedicated GitHub branch.
Never authorizes routing. No credentials in files or logs.
"""
import base64, datetime as dt, gzip, hashlib, io, json, os, re, sys, urllib.error, urllib.request, zipfile
from pathlib import Path
import ndw_core as c

REPO='vanhapapp-stack/vhd-ndw-closures'
BRANCH='ndw-data'
NAME='latest.json.gz'
BASE='https://api.github.com/repos/'+REPO
FEEDS=set(c.FEEDS)
LIMIT=512*1024

def require(ok, message):
    if not ok: raise ValueError(message)

def decode(blob):
    require(len(blob)<=LIMIT,'compressed size')
    with gzip.GzipFile(fileobj=io.BytesIO(blob)) as f: raw=f.read(8*1024*1024+1)
    require(len(raw)<=8*1024*1024,'decoded size')
    d=json.loads(raw)
    require(d['schema']=='field053-candidates-research-v2' and d['mode']=='live_snapshot','schema or mode')
    require(d['diagnostic_only'] is True and d['routing_authorized'] is False,'routing gate')
    require(set(d['source_sha256'])==FEEDS and all(re.fullmatch(r'[0-9a-f]{64}',v) for v in d['source_sha256'].values()),'source hashes')
    evaluated=c.instant(d['evaluated_at_utc']); pub=c.instant(d['publication'])
    require(evaluated is not None and pub is not None and pub<=evaluated,'snapshot dates')
    require(d['research_age_within_threshold'] is True and 0<=(evaluated-pub).total_seconds()<=3600,'planning age at evaluation')
    rows=d['records'];require(isinstance(rows,list) and len(rows)<=5000,'record count')
    ids=set()
    for r in rows:
        require(r['routing_authorized'] is False and r['source']==c.FEEDS[-1] and r['kind']=='roadClosed' and r['status']=='implemented' and r['compliance']=='mandatory','record gate')
        require(isinstance(r['id'],str) and r['id'] and r['id'] not in ids,'identity gate');ids.add(r['id'])
        require(c.instant(r['start'])<=evaluated<c.instant(r['active_until'])<=c.instant(r['end']),'record validity')
    return d

def validate(path, now):
    with zipfile.ZipFile(path) as z:
        expected={'REPORT.json','CANDIDATES_RESEARCH.json.gz','SHA256SUMS.txt'}
        require(set(z.namelist())==expected and len(z.namelist())==3,'archive members')
        require(all(x.file_size<=LIMIT for x in z.infolist()),'archive size')
        require(z.testzip() is None,'ZIP CRC')
        blob=z.read('CANDIDATES_RESEARCH.json.gz'); report=z.read('REPORT.json')
        manifest=z.read('SHA256SUMS.txt').decode().splitlines()
        require(len(manifest)==2 and set(manifest)=={c.digest(blob)+'  CANDIDATES_RESEARCH.json.gz',c.digest(report)+'  REPORT.json'},'manifest')
    d=decode(blob); r=json.loads(report)
    require(r['mode']=='live_snapshot' and r['stage']=='FIELD053_A8A' and r['routing_authorized'] is False,'report gate')
    require(r['additional_candidates']==len(d['records']) and r['compact_gzip_bytes']==len(blob) and r['evaluated_at_utc']==d['evaluated_at_utc'],'report mismatch')
    require(set(r['feeds'])==FEEDS and r['feeds'][c.FEEDS[-1]]['publication']==d['publication'],'publication mismatch')
    at=c.instant(d['evaluated_at_utc']); require(0<=(now-at).total_seconds()<=300,'evaluation freshness')
    for n in c.FEEDS:
        v=r['feeds'][n]; p=c.instant(v['publication']); require(v['http_status']==200 and p is not None and p<=at and 0<=(now-p).total_seconds()<=(3600 if n==c.FEEDS[-1] else 900),'source freshness: '+n)
    return blob,d

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def api(method,path,body=None,allow_missing=False):
    token=os.environ['GH_TOKEN'];require(bool(token),'missing workflow token')
    req=urllib.request.Request(BASE+path, data=None if body is None else json.dumps(body).encode(),method=method,headers={'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json','Content-Type':'application/json','User-Agent':'VHD-NDW-diagnostic','X-GitHub-Api-Version':'2022-11-28'})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=30) as resp:
            raw=resp.read(4*1024*1024+1);require(len(raw)<=4*1024*1024,'API limit');return json.loads(raw)
    except urllib.error.HTTPError as e:
        if e.code==404 and allow_missing:return None
        raise RuntimeError('GitHub API '+method+' HTTP '+str(e.code)) from None

def publish(blob,d,base_sha,call=api):
    require(re.fullmatch('[0-9a-f]{40}',base_sha) is not None,'base SHA')
    ref=call('GET','/git/ref/heads/'+BRANCH,allow_missing=True)
    if ref is None:
        call('POST','/git/refs',{'ref':'refs/heads/'+BRANCH,'sha':base_sha})
    previous=call('GET','/contents/'+NAME+'?ref='+BRANCH,allow_missing=True)
    body={'message':'NDW diagnostic snapshot '+d['evaluated_at_utc'],'content':base64.b64encode(blob).decode(),'branch':BRANCH}
    if previous is not None:
        require(previous['type']=='file' and previous['encoding']=='base64','previous file type')
        old_blob=base64.b64decode(previous['content']);old=decode(old_blob)
        require(c.instant(d['evaluated_at_utc'])>=c.instant(old['evaluated_at_utc']) and c.instant(d['publication'])>=c.instant(old['publication']),'refusing older snapshot')
        if old_blob==blob: print('Unchanged diagnostic snapshot');return
        require(c.instant(d['evaluated_at_utc'])>c.instant(old['evaluated_at_utc']),'conflicting snapshot timestamp')
        body['sha']=previous['sha']
    result=call('PUT','/contents/'+NAME,body)
    require(result['content']['path']==NAME and result['content']['size']==len(blob),'publication response')
    print('PUBLISHED diagnostic only:',len(blob),'bytes',len(d['records']),'candidates; commit',result['commit']['sha'])

if __name__=='__main__':
    require(os.environ.get('GITHUB_REPOSITORY')==REPO and os.environ.get('GITHUB_REF')=='refs/heads/main','repository/branch gate')
    path=Path(sys.argv[1]);blob,d=validate(path,c.utcnow());publish(blob,d,os.environ['GITHUB_SHA'])
