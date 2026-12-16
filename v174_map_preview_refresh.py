#!/usr/bin/env python3
"""V174: refresh isolated DEBUG map preview only."""
import argparse, base64, collections, gzip, json, re, subprocess, zipfile
from ndw_core import FEEDS, BICYCLE, parse_feed, dist, digest, stamp, instant, fetch, utcnow
REPO='vanhapapp-stack/vhd-ndw-closures'
BRANCH='v174-map-only-preview'
PREVIEW_FILE='map-preview.json.gz'
PREVIEW_SCHEMA='field053-map-preview-v1'
ALLOWED_REASONS={'carriageway_scope_review','not_implemented_mandatory'}
CITIES=(('Eindhoven',51.4416,5.4697),('Helmond',51.4793,5.6570),('Tilburg',51.5555,5.0913),('Breda',51.5719,4.7683))


def preview_eligible(r):
    return (set(r['filter_reasons']) <= ALLOWED_REASONS and r['kind'] in ('roadClosed','carriagewayClosures')
            and r['status'] in ('approved','implemented') and r['compliance']=='mandatory')


def build_preview(content,at,mode):
    parsed={}; stats={}
    for i,n in enumerate(FEEDS):
        parsed[n],stats[n]=parse_feed(content[n],at)
        if not 0<=stats[n]['publication_age_seconds']<=(3600 if i==2 else 900):
            raise ValueError('Nieaktualne dane NDW: '+n)
    planning=parsed[FEEDS[-1]]
    counts=collections.Counter(r['id'] for r in planning)
    old=[r for r in planning if r['candidate_only'] and counts[r['id']]==1]
    selected=[r for r in planning if preview_eligible(r) and counts[r['id']]==1]
    fields=('id','version','version_time','source_names','kind','status','probability','compliance','start','end','active_until','vehicle_types','points','direction_fields','length_m','legacy_obstacles')
    items=[]
    for r in selected:
        item={k:r[k] for k in fields}
        item.update(direction_evidence='ALERT_C_PRESENT_REVIEW' if r['direction_fields']['alertCDirectionCoded'] else 'NO_ALERT_C_DIRECTION_REVIEW',source=FEEDS[-1],routing_authorized=False,cross_source_conflict=False)
        items.append(item)
    items.sort(key=lambda r:r['id'])
    obj={'schema':PREVIEW_SCHEMA,'mode':mode,'evaluated_at_utc':stamp(at),'publication':stats[FEEDS[-1]]['publication'],'diagnostic_only':True,'routing_authorized':False,'source_sha256':{n:digest(content[n]) for n in FEEDS},'records':items}
    raw=json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    b=gzip.compress(raw,mtime=0)
    # Match the existing Android reader's hard limits before publishing.
    assert len(items)<=5000 and len(raw)<=4*1024*1024 and len(b)<=512*1024
    assert sum(len(r['points']) for r in items)<=100000
    assert len({r['id'] for r in items})==len(items)
    assert {r['id'] for r in old}<={r['id'] for r in items}
    for r in items:
        assert re.fullmatch(r'[A-Za-z0-9_.:-]{1,512}',r['id']) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',r['version'])
        assert instant(r['start'])<=at<instant(r['active_until'])<=instant(r['end'])
        assert not r['routing_authorized'] and r['id']!=BICYCLE
        assert not re.search('NARROW_LANES|CLOSED_LANES',r['id'],re.I)
        assert not r['vehicle_types'] or 'lorry' in r['vehicle_types']
        assert 2<=len(r['points'])<=10000 and len(set(r['points']))==len(r['points'])
    report={'evaluated_at_utc':stamp(at),'publication':obj['publication'],'strict':len(old),'map_preview':len(items),'additional':len(items)-len(old),'raw_bytes':len(raw),'gzip_bytes':len(b),'point_count':sum(len(r['points']) for r in items),'cities':{}}
    print('DOTYCHCZAS:',len(old),' | MAPA TESTOWA:',len(items),' | DODATKOWE:',len(items)-len(old),flush=True)
    for name,lat,lon in CITIES:
        def near(r): return any(dist((lat,lon),p)<10000 for p in r['points'])
        a=sum(near(r) for r in old); q=sum(near(r) for r in selected)
        report['cities'][name]={'strict':a,'map_preview':q}
        print(name,':',a,'->',q,flush=True)
    print('LIMIT DANYCH: PASS',len(b),'bajtow gzip; ZMIANA TRASOWANIA: NIE',flush=True)
    return b,report


def gh_call(path,method='GET',body=None,allow_missing=False):
    cmd=['gh','api','--method',method,path]
    if body is not None: cmd+=['--input','-']
    p=subprocess.run(cmd,input=json.dumps(body) if body is not None else None,text=True,capture_output=True,timeout=120)
    if p.returncode:
        if allow_missing and ('HTTP 404' in p.stderr or 'HTTP 404' in p.stdout): return None
        raise RuntimeError('GitHub API: '+p.stderr.strip()[:500])
    return json.loads(p.stdout)


def publish_preview(blob):
    prefix='repos/'+REPO
    ref=gh_call(prefix+'/git/ref/heads/'+BRANCH,allow_missing=True)
    if ref is None:
        raise ValueError('Missing preview branch')
    endpoint=prefix+'/contents/'+PREVIEW_FILE
    previous=gh_call(endpoint+'?ref='+BRANCH,allow_missing=True)
    body={'message':'V174: isolated DEBUG map preview (no routing)','branch':BRANCH,'content':base64.b64encode(blob).decode()}
    if previous is not None:
        original=json.loads(gzip.decompress(base64.b64decode(previous['content'])))
        if original.get('schema')!=PREVIEW_SCHEMA or original.get('routing_authorized') is not False:
            raise ValueError('Istniejacy plik nie jest nasza baza testowa; przerwano.')
        body['sha']=previous['sha']
    result=gh_call(endpoint,'PUT',body)
    check=gh_call(endpoint+'?ref='+BRANCH)
    assert base64.b64decode(check['content'])==blob
    print('GITHUB: PASS, osobna galaz testowa:',BRANCH,'commit:',result['commit']['sha'],flush=True)


def main():
    p=argparse.ArgumentParser(); p.add_argument('--replay-raw'); p.add_argument('--at'); a=p.parse_args()
    if a.replay_raw:
        if not a.at or instant(a.at) is None: p.error('Replay requires --at UTC')
        with zipfile.ZipFile(a.replay_raw) as z: content={n:z.read(n) for n in FEEDS}
        build_preview(content,instant(a.at),'historical_replay'); return
    content={}
    for n in FEEDS:
        content[n],meta=fetch(n)
        print('NDW OK:',n,meta['network_body_bytes'],flush=True)
    b,report=build_preview(content,utcnow(),'live_snapshot')
    # Never create or publish to a different branch from the tested preview.
    if gh_call('repos/'+REPO+'/git/ref/heads/'+BRANCH,allow_missing=True) is None:
        raise ValueError('Missing preview branch')
    publish_preview(b)

if __name__=='__main__': main()
