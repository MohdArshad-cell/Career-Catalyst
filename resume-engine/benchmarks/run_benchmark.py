"""Synthetic benchmark. Offline execution never constructs a provider client."""
import argparse
from functools import partial
import json
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
import pymupdf
from app.generator import ResumeGenerator
from app.services.tailor.contracts import LocalRequest
from app.services.tailor.local import analyze_tailor, score_content
from app.services.tailor.ingest import import_text
from app.services.tailor.layout import CAPACITY
from app.services.tailor.planner import prioritize
from app.services.tailor.orchestrator import apply_edits, prepare_rewrite
from app.services.tailor.validation import verify_patch
from app.services.tailor.rewrite import Patch
from app.services.tailor.export_checks import check_pdf, normalize, layout_advisories


def timed(stats, key, fn, *args):
    start = perf_counter()
    try:
        return fn(*args)
    finally:
        stats[key] = round((perf_counter()-start)*1000, 2)


def render(out, name, template, data, stats, preview):
    path = out / (name + '.pdf')
    try:
        _, pdf = timed(stats, 'render', ResumeGenerator().render_preview, template, data)
        path.write_bytes(pdf)
        pages, _, errors = timed(stats, 'extract', check_pdf, pdf, data)
        result = timed(stats,'poppler',partial(subprocess.run,capture_output=True,check=True,timeout=10),
                       ['pdftotext','-enc','UTF-8',str(path),'-'])
        text = normalize(result.stdout.decode('utf8'))
        fields = [data['personal_info']['email'], data['personal_info']['fullName'], 'Example Institute',
                  'Team presentation award']
        for item in data['experience']:
            fields.extend(item[k] for k in ['role','company','startDate','endDate'])
        for section in ['experience','projects']:
            for item in data[section]:
                fields.extend(item['descriptionPoints'])
        missing = [x for x in fields if normalize(x) not in text]
        with pymupdf.open(stream=pdf,filetype='pdf') as doc:
            if not any('example.org/portfolio' in link.get('uri','') for pg in doc for link in pg.get_links()):
                errors.append('missing hyperlink')
            if preview:
                doc[0].get_pixmap().save(str(path.with_suffix('.png')))
        return dict(pdf=path.name,pages=pages,errors=errors,poppler_missing=missing,
                    warnings=layout_advisories(pdf,data))
    except Exception as exc:
        return dict(errors=[type(exc).__name__ + ' ' + str(exc)[:120]],pages=0)


def run(case, out):
    ann = json.loads(case.read_text())
    key = ann['candidate']
    template = list(CAPACITY)[(int(key)-1)%6]
    text = (ROOT/'resumes'/f'{key}.json').read_text(encoding='utf8')
    jd = (ROOT/'job_descriptions'/f'{case.stem}.txt').read_text(encoding='utf8')
    stats = dict(database=None,gemini=None)
    request = LocalRequest(resume_text=text,job_description=jd,template_name=template,local_only=True)
    before = {}
    original = import_text(text)['resume']
    base = out / (key + '-original.json')
    if not base.exists():
        base.write_text(json.dumps(render(out,key+'-original',template,original,before,False)))
    start = perf_counter()
    from app.services.tailor import local
    from unittest.mock import patch
    def measure(key, fn):
        return lambda *args: timed(stats,key,fn,*args)
    with patch.object(local,'import_text',measure('import',local.import_text)), \
         patch.object(local,'extract_requirements',measure('jd',local.extract_requirements)), \
         patch.object(local,'match_requirements',measure('match',local.match_requirements)):
        req, profile, facts, report, _ = analyze_tailor(request,None,'benchmark')
    stats['normalize_and_report'] = round((perf_counter()-start)*1000-sum(x or 0 for x in stats.values()),2)
    plan = timed(stats,'plan',prepare_rewrite,original,facts,report,template)
    proposals = []
    for f in facts:
        if plan and f.id in plan.allowed_ids:
            new = re.sub('^(Developed|Created) ', 'Built ', f.text).replace(' using ', ' with ')
            if new.startswith('Worked on '):
                new = 'Contributed to '+new[10:]
            if new != f.text:
                proposals.append(dict(id=f.id,parent_id=f.parent_id,evidence_ids=[f.id],text=new))
    edits, restored = timed(stats,'verify',verify_patch,Patch(bullets=proposals),facts,plan.allowed_ids if plan else [])
    if edits:
        final = apply_edits(original,facts,[dict(id=k,text=v) for k,v in edits.items()],report)
    else:
        final,_ = prioritize(apply_edits(original,facts,[],report),partial(score_content,req))
    layout = render(out,case.stem,template,final,stats,ann['match']=='strong')
    stats['total'] = round((perf_counter()-start)*1000,2)
    row = dict(case=case.stem,annotation=ann,template=template,original=original,legacy=None,
               v2=final,mode='scripted' if edits else 'local',timings_ms=stats,layout=layout,
               baseline=json.loads(base.read_text()),report=report.model_dump(),proposals=proposals,
               edits=edits,restored=restored,import_warnings=profile['warnings'],
               estimated_input=plan.estimated_input if plan else 0,requests=0)
    (out/(case.stem+'.json')).write_text(json.dumps(row,indent=2),encoding='utf8')
    print(case.stem,layout['pages'],layout['errors'][:1],len(layout.get('poppler_missing',[])),flush=True)


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode',choices=['offline','live','report','compare'],default='offline')
    parser.add_argument('--case')
    parser.add_argument('--limit',type=int)
    parser.add_argument('--version',default='current')
    parser.add_argument('--against',default='initial')
    args = parser.parse_args()
    if not all(re.fullmatch('[A-Za-z0-9_-]+',x) for x in (args.version,args.against)):
        parser.error('Invalid version label')
    out = ROOT/'generated_outputs'/args.version
    if args.mode=='live':
        from budget import preflight
        preflight(args.limit)
    if args.mode=='offline':
        out.mkdir(exist_ok=True,parents=True)
        cases = [p for p in sorted((ROOT/'annotations').glob('*.json')) if not args.case or p.stem==args.case]
        if not cases:
            parser.error('Unknown case')
        for case in cases[:args.limit]:
            run(case,out)
    from evaluate import report
    report(out, out.parent/args.against if args.mode=='compare' else None)
