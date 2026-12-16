#!/usr/bin/env python3
"""FIELD-053 A6 compact source generator (research only). Python 3.9+.
One-shot; no Android, graph, server deployment or routing authorisation.
"""
import argparse, collections, datetime as dt, gzip, hashlib, io, json, math, re, sys, time, zipfile
from pathlib import Path
import xml.etree.ElementTree as ET

BASE='http://datex2.eu/schema/3/'
S='{'+BASE+'situation}'; C='{'+BASE+'common}'; L='{'+BASE+'locationReferencing}'; M='{'+BASE+'messageContainer}'
X='{http://www.w3.org/2001/XMLSchema-instance}type'
FEEDS=('actueel_beeld.xml.gz','tijdelijke_verkeersmaatregelen_afsluitingen.xml.gz','planningsfeed_wegwerkzaamheden_en_evenementen.xml.gz')
TARGET='AND01_E527FE3123A24A1085ED25B7241E7573_3D9D40915B1E4272A6D3666A68F37DCA'
BICYCLE='AND01_E527FE3123A24A1085ED25B7241E7573_ABFEE1A026AD44C8B65E0DDDBC37D14C'
MAX_XML=256*1024*1024; MAX_WIRE=32*1024*1024; MAX_RECORDS=100000

def instant(s):
    if not s: return None
    if not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)',s): return None
    try: return dt.datetime.fromisoformat(re.sub(r'(\.\d{6})\d+',r'\1',s).replace('Z','+00:00')).astimezone(dt.timezone.utc)
    except ValueError: return None

def stamp(t): return t.isoformat() if t is not None else None

def one(e,tag):
    a=e.findall(tag); return a[0] if len(a)==1 else None

def value(e,tag):
    x=one(e,tag); return (x.text or '').strip() if x is not None else None

def dist(a,b):
    return math.hypot((b[0]-a[0])*111195,(b[1]-a[1])*111195*math.cos(math.radians((a[0]+b[0])/2)))

class Guard:
    def __init__(self,src): self.src=src; self.n=0; self.tail=b''
    def read(self,n):
        data=self.src.read(n); self.n+=len(data)
        if self.n>MAX_XML: raise ValueError('XML limit')
        check=(self.tail+data).upper()
        if b'<!DOCTYPE' in check or b'<!ENTITY' in check or b'\x00' in check: raise ValueError('XML declaration prohibited')
        self.tail=check[-16:]; return data

def examine(e,now,pub):
    kind=value(e,S+'roadOrCarriagewayOrLaneManagementType')
    if kind not in ('roadClosed','carriagewayClosures'): return None
    row={'id':e.get('id'),'version':e.get('version'),'kind':kind,'status':value(e,S+'operatorActionStatus'),'probability':value(e,S+'probabilityOfOccurrence'),'compliance':value(e,S+'complianceOption'),'version_time':value(e,S+'situationRecordVersionTime')}
    reasons=[]
    if not row['id'] or not row['version'] or e.get(X,'').split(':')[-1]!='RoadOrCarriagewayOrLaneManagement': reasons.append('identity_or_type_review')
    if kind!='roadClosed': reasons.append('carriageway_scope_review')
    if re.search('NARROW_LANES|CLOSED_LANES',row['id'] or '',re.I): reasons.append('lane_scope_review')
    if row['status']!='implemented' or row['compliance']!='mandatory': reasons.append('not_implemented_mandatory')
    if row['probability'] not in ('certain','probable'): reasons.append('probability_review')
    vt=instant(row['version_time'])
    if vt is None or vt>pub: reasons.append('version_time_review')
    validity=one(e,S+'validity'); spec=one(validity,C+'validityTimeSpecification') if validity is not None else None
    start=end=until=None
    if spec is None or value(validity,C+'validityStatus') not in ('active','definedByValidityTimeSpec'): reasons.append('validity_review')
    else:
        start=instant(value(spec,C+'overallStartTime')); end=instant(value(spec,C+'overallEndTime'))
        periods=spec.findall(C+'validPeriod'); active=[]; valid=True
        if any(x.tag not in (C+'overallStartTime',C+'overallEndTime',C+'validPeriod') for x in spec) or not start or not end or end<=start or len(periods)>100: valid=False
        for p in periods:
            a=instant(value(p,C+'startOfPeriod')); b=instant(value(p,C+'endOfPeriod'))
            if any(x.tag not in (C+'startOfPeriod',C+'endOfPeriod') for x in p) or a is None or b is None or b<=a: valid=False; continue
            if a<=now<b: active.append(b)
        if not valid: reasons.append('validity_review')
        elif not start<=now<end: reasons.append('outside_overall_window')
        elif periods and not active: reasons.append('outside_valid_period')
        else: until=min([end]+active)
    row.update(start=stamp(start),end=stamp(end),active_until=stamp(until))
    nodes=e.findall(S+'forVehiclesWithCharacteristicsOf'); types=[(v.text or '').strip() for n in nodes for v in n.findall(C+'vehicleType')]
    row['vehicle_types']=types
    if nodes and (any(not list(n) or any(v.tag!=C+'vehicleType' or not (v.text or '').strip() or list(v) for v in n) for n in nodes)): reasons.append('vehicle_characteristics_review')
    elif nodes and 'lorry' not in types: reasons.append('not_lorry_scope')
    if e.findall(S+'impact//'+S+'numberOfOperationalLanes') or e.findall(S+'impact//'+C+'numberOfOperationalLanes'): reasons.append('lane_impact_review')
    loc=one(e,S+'locationReference'); lines=loc.findall('.//'+L+'gmlLineString') if loc is not None else []
    points=[]
    if len(lines)==1 and lines[0].get('srsName')=='WGS 84':
        try:
            vals=(value(lines[0],L+'posList') or '').split(); assert 4<=len(vals)<=20000 and len(vals)%2==0
            points=[(float(vals[i]),float(vals[i+1])) for i in range(0,len(vals),2)]
            assert all(math.isfinite(a) and math.isfinite(b) and 50.5<=a<=54 and 3<=b<=7.5 for a,b in points)
            assert len(set(points))==len(points)
        except (ValueError,AssertionError): points=[]
    if not points: reasons.append('geometry_review')
    row['points']=points; row['length_m']=round(sum(dist(a,b) for a,b in zip(points,points[1:])),3)
    row['direction_fields']={k:[(v.text or '').strip() for v in loc.findall('.//'+L+k)] if loc is not None else [] for k in ('alertCDirectionCoded','alertCAffectedDirection','alertCLocationCountryCode','alertCLocationTableNumber','alertCLocationTableVersion','directionRelativeOnLinearSection','directionBound')}
    row['comments']=[(v.text or '').strip() for n in e.findall(S+'generalPublicComment') for v in n.findall('.//'+C+'value')]
    row['source_names']=[(v.text or '').strip() for n in e.findall(S+'source') for v in n.findall('.//'+C+'value')]
    row['filter_reasons']=reasons
    row['candidate_only']=not reasons
    # These are existing-code obstacles, NOT permission to bypass any of them.
    legacy=[]; d=row['direction_fields']
    if row['probability']!='certain': legacy.append('probable_not_certain')
    if d['alertCLocationCountryCode']!=['8'] or d['alertCLocationTableNumber'] not in (['6.13'],['6.14']) or d['alertCLocationTableVersion']!=['A'] or d['alertCDirectionCoded'] not in (['positive'],['negative']) or d['alertCAffectedDirection']!=['aligned']: legacy.append('missing_supported_alert_c')
    if nodes and not (len(nodes)==1 and types==['lorry'] and len(nodes[0])==1): legacy.append('multi_or_other_vehicle_scope')
    if not 3<=len(points)<=128: legacy.append('point_count')
    if not 100<=row['length_m']<=20000: legacy.append('length_outside_100_20000_m')
    row['legacy_obstacles']=legacy
    return row

def parse_feed(raw,now):
    if len(raw)>MAX_WIRE: raise ValueError('wire limit')
    records=0; pub=None; rows=[]; stack=[]; root=None; t=time.monotonic()
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        guard=Guard(stream)
        for event,e in ET.iterparse(guard,events=('start','end')):
            if event=='start':
                stack.append(e)
                if root is None:
                    root=e
                    if e.tag!=M+'messageContainer' or e.get('modelBaseVersion')!='3': raise ValueError('unexpected root')
                continue
            parent=stack[-2] if len(stack)>1 else None
            if e.tag==C+'publicationTime' and parent is not None and parent.tag==M+'payload':
                if pub is not None: raise ValueError('duplicate publication')
                pub=instant(e.text)
                if pub is None or pub>now: raise ValueError('invalid publication')
            if e.tag==S+'situationRecord':
                if pub is None: raise ValueError('record before publication')
                records+=1
                if records>MAX_RECORDS: raise ValueError('records limit')
                row=examine(e,now,pub)
                if row is not None: rows.append(row)
                if parent is not None: parent.remove(e)
                e.clear()
            elif e.tag==S+'situation':
                if parent is not None: parent.remove(e)
                e.clear()
            stack.pop()
        size=guard.n
    if pub is None: raise ValueError('missing publication')
    counts=collections.Counter(r['kind'] for r in rows)
    failures=collections.Counter(k for r in rows for k in r['filter_reasons'])
    duplicate=collections.Counter(r['id'] for r in rows)
    return rows, {'publication':stamp(pub),'publication_age_seconds':(now-pub).total_seconds(),'records':records,'closure_records':len(rows),'kinds':dict(counts),'candidate_only':sum(r['candidate_only'] for r in rows),'filter_reason_counts_nonexclusive':dict(failures),'duplicate_ids':sum(n>1 for n in duplicate.values()),'wire_bytes':len(raw),'xml_bytes':size,'parse_seconds':round(time.monotonic()-t,3)}


# A6: reuse the proven bounded XML reader, with verified conditional HTTP cache.
import os, tempfile, subprocess, urllib.request, urllib.error
BASE_URL='https://opendata.ndw.nu/'
LIMIT_AGE=3600 # research threshold only, not a production policy

def digest(b): return hashlib.sha256(b).hexdigest()
def utcnow(): return dt.datetime.now(dt.timezone.utc)
def encoded(obj): return (json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf-8')

def read_capture(path):
    with zipfile.ZipFile(path) as z:
        names=z.namelist()
        expected=set(FEEDS)|{'REPORT.json','SHA256SUMS.txt'}
        if set(names)!=expected or len(names)!=len(expected): raise ValueError('capture members')
        if z.getinfo('SHA256SUMS.txt').file_size>65536: raise ValueError('manifest limit')
        manifest={n:h for h,n in (line.split('  ',1) for line in z.read('SHA256SUMS.txt').decode().splitlines() if line.strip())}
        if set(manifest)!=expected-{'SHA256SUMS.txt'}: raise ValueError('capture manifest')
        content={}
        for n,h in manifest.items():
            if z.getinfo(n).file_size>MAX_WIRE: raise ValueError('capture size limit')
            b=z.read(n)
            if digest(b)!=h: raise ValueError('SHA mismatch '+n)
            content[n]=b
        meta=json.loads(content.pop('REPORT.json'))
    byname={r['file']:r for r in meta['feeds']}
    if set(byname)!=set(FEEDS) or len(meta['feeds'])!=len(FEEDS): raise ValueError('capture feed metadata')
    for n,r in byname.items():
        if r['url']!=BASE_URL+n or r['sha256']!=digest(content[n]) or not instant(r['completed_utc']): raise ValueError('capture feed integrity '+n)
    return content,byname

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def fetch(n,old=None,meta=None,opener=None):
    opener=opener or urllib.request.build_opener(NoRedirect())
    url=BASE_URL+n
    headers={'User-Agent':'VanHappenDriver-FIELD053-research/1','Accept-Encoding':'identity'}
    if old is not None and meta is not None:
        for key,header in [('etag','If-None-Match'),('last_modified','If-Modified-Since')]:
            v=meta.get(key)
            if isinstance(v,str) and 0<len(v)<512 and '\n' not in v and '\r' not in v: headers[header]=v
    started=utcnow(); start_mon=time.monotonic()
    try:
        response=opener.open(urllib.request.Request(url,headers=headers),timeout=30)
    except urllib.error.HTTPError as e:
        if e.code!=304 or old is None or not any(k.startswith('If-') for k in headers): raise
        with e:
            if e.geturl()!=url: raise ValueError('304 URL mismatch')
            return old,dict(meta,file=n,url=url,started_utc=stamp(started),completed_utc=stamp(utcnow()),http_status=304,network_body_bytes=0,cache_reused=True,sha256=digest(old),wire_bytes=len(old))
    with response as r:
        if r.status!=200 or r.geturl()!=url: raise ValueError('Unexpected HTTP or URL')
        length=r.headers.get('Content-Length')
        if length and (not length.isdecimal() or int(length)>MAX_WIRE): raise ValueError('HTTP size limit')
        chunks=[]; total=0
        while True:
            b=r.read(128*1024)
            if not b: break
            total+=len(b)
            if total>MAX_WIRE or time.monotonic()-start_mon>120: raise ValueError('HTTP limit')
            chunks.append(b)
        raw=b''.join(chunks)
        if length and len(raw)!=int(length): raise ValueError('HTTP truncated')
        return raw,{'file':n,'url':url,'started_utc':stamp(started),'completed_utc':stamp(utcnow()),'http_status':200,'network_body_bytes':len(raw),'cache_reused':False,'wire_bytes':len(raw),'sha256':digest(raw),'etag':r.headers.get('ETag'),'last_modified':r.headers.get('Last-Modified')}

def write_zip(path,entries):
    if path.exists(): raise FileExistsError(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.field053_',suffix='.zip',dir=path.parent);os.close(fd)
    try:
        manifest=''.join(digest(b)+'  '+n+'\n' for n,b in sorted(entries.items())).encode()
        with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            for n,b in entries.items(): z.writestr(n,b)
            z.writestr('SHA256SUMS.txt',manifest)
        with zipfile.ZipFile(tmp) as z:
            if z.testzip() is not None or any(digest(z.read(n))!=digest(b) for n,b in entries.items()): raise ValueError('ZIP verification')
        # Avoid replacing a user file if an identically named output exists.
        os.link(tmp,path)
    finally: os.unlink(tmp)

def generate(content,meta,at,mode):
    rows={}; stats={}
    for n in FEEDS:
        rows[n],stats[n]=parse_feed(content[n],at)
    current=collections.defaultdict(list)
    for n in FEEDS[:2]:
        for r in rows[n]: current[r['id']].append((n,r))
    counts=collections.Counter(r['id'] for r in rows[FEEDS[-1]])
    fields=('id','version','version_time','source_names','kind','status','probability','compliance','start','end','active_until','vehicle_types','points','direction_fields','length_m','legacy_obstacles')
    candidates=[]; overlap=[]; reasons=collections.Counter(); direction=collections.Counter()
    for r in rows[FEEDS[-1]]:
        if not r['candidate_only']:
            continue
        if counts[r['id']]!=1:
            reasons['duplicate_planning_id']+=1; continue
        if r['id'] in current:
            others=current[r['id']]
            # Never prefer a planning record over a current one based only on ID/version.
            compare=('version','version_time','kind','status','probability','compliance','start','end','active_until','vehicle_types','points','direction_fields')
            overlap.append({'id':r['id'],'planning_version':r['version'],'current':[{'source':n,'version':o['version'],'different_fields':[k for k in compare if r[k]!=o[k]]} for n,o in others]})
            reasons['current_id_retained_for_comparison']+=1
        d=r['direction_fields']; code=d['alertCDirectionCoded']
        label='ALERT_C_PRESENT_REVIEW' if code else 'NO_ALERT_C_DIRECTION_REVIEW'
        direction[label]+=1
        item={k:r[k] for k in fields}
        item.update(direction_evidence=label,source=FEEDS[-1],routing_authorized=False,
                    cross_source_overlap=r['id'] in current,
                    cross_source_conflict=bool(r['id'] in current and any(x['different_fields'] for x in overlap[-1]['current'])))
        candidates.append(item)
    candidates.sort(key=lambda r:r['id'])
    age=stats[FEEDS[-1]]['publication_age_seconds']
    obj={'schema':'field053-candidates-research-v2','mode':mode,'evaluated_at_utc':stamp(at),'publication':stats[FEEDS[-1]]['publication'],'publication_age_seconds':age,'research_age_threshold_seconds':LIMIT_AGE,'research_age_within_threshold':0<=age<=LIMIT_AGE,'diagnostic_only':True,'routing_authorized':False,'source_sha256':{n:digest(content[n]) for n in FEEDS},'records':candidates}
    b=gzip.compress(json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode(),mtime=0)
    target=next((r for r in rows[FEEDS[-1]] if r['id']==TARGET),None)
    rep={'stage':'FIELD053_A6','mode':mode,'evaluated_at_utc':stamp(at),'feeds':{n:dict(stats[n],http_status=meta[n]['http_status'],network_body_bytes=meta[n].get('network_body_bytes'),etag=meta[n].get('etag'),last_modified=meta[n].get('last_modified')) for n in FEEDS},'additional_candidates':len(candidates),'cross_source_overlap_count':len(overlap),'cross_source_overlap':overlap,'excluded_after_candidate_filter':dict(reasons),'direction_evidence':dict(direction),'target':target,'target_in_compact':any(r['id']==TARGET for r in candidates),'compact_gzip_bytes':len(b),'routing_authorized':False,'limits':['Research only. No direction authorisation; a GML match is not proof of both directions.','No automatic merging of different versions or overlapping geometry with different IDs.','No carriagewayClosures authorisation, special vehicle characteristics, complex schedules or lane closures.','Source age threshold is for this research report only; not a production routing TTL.','Live fetch is not a historical snapshot of the incident.']}
    assert all(not r['routing_authorized'] and instant(r['start'])<=at<instant(r['active_until'])<=instant(r['end']) for r in candidates)
    assert len({r['id'] for r in candidates})==len(candidates)
    assert not any(r['id']==BICYCLE for r in candidates)
    assert json.dumps(json.loads(gzip.decompress(b)),ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()==gzip.decompress(b)
    return rep,b

def run(args):
    folder=args.downloads.expanduser().resolve();folder.mkdir(parents=True,exist_ok=True)
    tag=dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    if args.replay:
        content,meta=read_capture(args.replay);at=max(instant(r['completed_utc']) for r in meta.values());mode='historical_replay'
        meta={n:dict(r,network_body_bytes=0) for n,r in meta.items()}
    else:
        old={};oldmeta={}
        files=sorted(list(folder.glob('V174_FIELD053_A6_RAW_*.zip'))+list(folder.glob('V174_FIELD053_NDW_DLA_CHATGPT_*.zip')),key=lambda p:p.stat().st_mtime,reverse=True)
        for path in files:
            try:
                old,oldmeta=read_capture(path);print('VERIFIED CACHE:',path.name);break
            except (OSError,ValueError,KeyError,zipfile.BadZipFile) as e: print('CACHE REJECTED:',path.name,type(e).__name__)
        content={};meta={}
        for n in FEEDS:
            content[n],meta[n]=fetch(n,old.get(n),oldmeta.get(n));print('HTTP',meta[n]['http_status'],n,'received',meta[n]['network_body_bytes'],flush=True)
        at=max(instant(r['completed_utc']) for r in meta.values());mode='live_snapshot'
    rep,b=generate(content,meta,at,mode)
    if not args.replay:
        raw=folder/('V174_FIELD053_A6_RAW_'+tag+'.zip')
        write_zip(raw,dict(content,**{'REPORT.json':encoded({'purpose':'FIELD053 A6 retained raw input','feeds':list(meta.values())})}))
        rep['local_raw_archive']=raw.name
    out=folder/('V174_FIELD053_A6_DLA_CHATGPT_'+tag+'.zip')
    write_zip(out,{'REPORT.json':encoded(rep),'CANDIDATES_RESEARCH.json.gz':b})
    print('ADDITIONAL CANDIDATES:',rep['additional_candidates'],'DIRECTION:',rep['direction_evidence'],'COMPACT BYTES:',len(b))
    print('TARGET PRESENT:',rep['target_in_compact'],'ROUTING AUTHORIZED: NO')
    print('OUTPUT:',out,flush=True)
    if sys.platform=='darwin': subprocess.run(['open','-R',str(out)],check=False)

if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('--downloads',type=Path,default=Path.home()/'Downloads');a.add_argument('--replay',type=Path,help='verified A1/A6 raw archive; no network');run(a.parse_args())
