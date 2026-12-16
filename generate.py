#!/usr/bin/env python3
"""FIELD053 A8A candidate-only pilot. Portable Python standard library."""
import argparse, gzip, hashlib, json
from pathlib import Path
import ndw_core as c

def main():
    p=argparse.ArgumentParser(); p.add_argument('--replay',type=Path); p.add_argument('--out',type=Path,required=True); a=p.parse_args()
    if a.out.exists(): raise SystemExit('Output directory must not exist')
    if a.replay:
        content,meta=c.read_capture(a.replay)
        at=max(c.instant(r['completed_utc']) for r in meta.values())
        mode='historical_replay'
        meta={n:dict(r,network_body_bytes=0) for n,r in meta.items()}
    else:
        content={};meta={}
        for n in c.FEEDS:
            content[n],meta[n]=c.fetch(n)
            print('HTTP',meta[n]['http_status'],n,meta[n]['network_body_bytes'],flush=True)
        at=c.utcnow();mode='live_snapshot'
    rep,b=c.generate(content,meta,at,mode)
    obj=json.loads(gzip.decompress(b))
    # Conservative pilot gates, not approved routing TTLs.
    for i,n in enumerate(c.FEEDS):
        age=rep['feeds'][n]['publication_age_seconds']
        if not 0<=age<=(3600 if i==2 else 900): raise ValueError('Stale source: '+n)
    if obj.get('routing_authorized') is not False or obj.get('diagnostic_only') is not True or any(x.get('routing_authorized') is not False for x in obj['records']): raise ValueError('Candidate safety gate')
    if len(b)>512*1024: raise ValueError('Compact size gate')
    # No raw feed or private user data published. Output is a disposable artifact only.
    a.out.mkdir(parents=True,exist_ok=False)
    rep['stage']='FIELD053_A8A';rep['publication_policy']='diagnostic_artifact_only';rep['pilot_max_age_seconds']={'current':900,'planning':3600}
    files={'REPORT.json':c.encoded(rep),'CANDIDATES_RESEARCH.json.gz':b}
    c.write_zip(a.out/'FIELD053_A8A_DLA_CHATGPT.zip',files)
    print('PASS candidates:',len(obj['records']),'bytes:',len(b),'routing authorized: NO',flush=True)
if __name__=='__main__': main()
