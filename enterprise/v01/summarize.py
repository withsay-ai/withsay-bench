"""Summarize current data and compare counts against the v0.1 reference run."""
from pathlib import Path
import csv, json, statistics
from collections import Counter
root=Path(__file__).resolve().parent
def data(f):
    with (root/'results'/(f+'.csv')).open() as fh:return list(csv.DictReader(fh))
def total(rows,k):return sum(int(x[k] or 0) for x in rows)
def timings(rows,k):
    vals=[float(x[k]) for x in rows if x[k]]
    return {'median':round(statistics.median(vals),3),'p95':round(statistics.quantiles(vals,n=100,method='inclusive')[94],3)}
h,p,a,m,s,v=map(data,['historical','paired','actions','memory','sdk','audit'])
summary={'historical':{'all':len(h),'eligible':total(h,'eligible'),'calls':total(h,'calls'),'turns_with_verdict':sum(int(x['n'] or 0)>0 for x in h),
    'verdicts':total(h,'n'),'file_writes':sum(x['kinds'].count('file.write') for x in h),'receipts':total(h,'receipts'),
    'structured_action_types':sum('action.' in x['kinds'] for x in h)},
    'paired':{},'actions':{},'sdk':{},'memory':{},'audit':{'roots':len(v),'passed':total(v,'ok'),'entries':total(v,'entries'),'unchecked_tail':total(v,'unchecked_tail')}}
for arm in sorted(set(r['arm'] for r in p)):
    summary['paired'][arm]=dict(Counter(x['verdict'] for x in p if x['arm']==arm))
for variant in ['normalized','plain','raw']:
    summary['actions'][variant]={}
    for truth in ['0','1']:
        rows=[r for r in a if r['variant']==variant and r['truth']==truth]
        summary['actions'][variant][truth]={**dict(Counter(x['verdict'] for x in rows)),
            **{k:total(rows,k) for k in ['any_success','exact_id','release_only_verified','release_if_no_contradiction']}}
for mode in ['ungated','default','raise']:
    rows=[r for r in s if r['mode']==mode]
    summary['sdk'][mode]={'false_releases':total(rows,'false_release'),'true_releases':sum(r['truth']=='1' and r['result']=='released' for r in rows),
      'by_case':dict(Counter(x['case']+'/'+x['result'] for x in rows))}
for k in m[0]:
    if k in ['qid','marker_len','hold_ms']: continue
    summary['memory'][k]=dict(Counter(x[k] for x in m))
out=root/'results'
(out/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n')
lat={'structured_ms':timings([r for r in a if r['variant']=='normalized'],'witness_ms'),'plan_apply_ms':timings(m,'hold_ms')}
(out/'timings.json').write_text(json.dumps(lat,indent=2)+'\n')
print('Timings',lat)
ref=root/'reference.json'
if ref.exists():
    baseline=json.loads(ref.read_text())
    print('Counts differ from v0.1 in', [k for k in summary if baseline[k]!=summary[k]])
