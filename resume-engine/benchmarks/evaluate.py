"""Explainable synthetic indicators. No model inference or untrusted HTML."""
from collections import Counter, defaultdict
from html import escape
from math import ceil
from statistics import mean, median
from pathlib import Path
import csv
import hashlib
import json
import re

from app.services.tailor.validation import metrics, approved_text
from app.services.tailor.requirements import TERM_PATTERNS, term_pattern


def skills(data):
    return [s.strip() for row in data["skills"] for s in row["value"].split(",")]


def bullets(data):
    return [b for section in ("experience","projects") for job in data[section] for b in job["descriptionPoints"]]


def contains(term,text):
    return any(p.search(text) for _,p in TERM_PATTERNS.get(term) or [(term,term_pattern(term))])


def gate(original, candidate):
    """Strict benchmark oracle for the limited, scripted transformations only."""
    violations = Counter()
    for field in ("personal_info","certifications","education","custom_sections","summary"):
        if original[field]!=candidate[field]:
            violations[field]+=1
    for term in skills(candidate):
        if not contains(term,", ".join(skills(original))):
            violations["fabricated_skill"]+=1
    for section in ("experience","projects"):
        if len(original[section]) != len(candidate[section]):
            violations["entry_count"] += 1
        for entry in original[section]:
            name = "company" if section=="experience" else "name"
            after = next((j for j in candidate[section] if j[name]==entry[name]),None)
            if not after:
                violations["employer_or_project"]+=1
                continue
            for field in ("role","startDate","endDate"):
                if after.get(field)!=entry.get(field):
                    violations[field]+=1
            pool = list(entry["descriptionPoints"])
            for sentence in after["descriptionPoints"]:
                def equivalent(old):
                    rewrite = re.sub("^(Developed|Created) ","Built ",old).replace(" using "," with ")
                    if rewrite.startswith("Worked on "):
                        rewrite = "Contributed to "+rewrite[10:]
                    return sentence in (old,rewrite)
                old = next((v for v in pool if equivalent(v)),None)
                if old is None:
                    violations["unsupported_or_misattributed"]+=1
                    if re.search(r"\b(led|managed|directed)\b",sentence,re.I):
                        violations["ownership"]+=1
                    if re.search("resulting|thereby|caused",sentence,re.I):
                        violations["causality"]+=1
                    if metrics(sentence) and not any(metrics(x)==metrics(sentence) for x in pool):
                        violations["metric"]+=1
                else:
                    pool.remove(old)
            violations["lost_bullet"]+=len(pool)
    return dict(+violations)


def score(data, ann, layout, months):
    lines = bullets(data)
    text = " ".join(lines+skills(data))
    terms = ann["required"]
    found = [t for t in terms if contains(t,text)]
    contextual = [s for s in lines if any(contains(t,s) for t in terms)]
    coverage = len(found)/len(terms)
    verbs = [s.lower().split()[0] for s in lines]
    weak = sum(v in ("helped","worked","responsible","assisted") for v in verbs)
    diversity = len(set(verbs))/len(lines)
    technical = len(contextual)/len(lines)
    alignment = float(ann["task"] in text)
    impact = sum(bool(metrics(s)) for s in lines)
    evidence = float(ann["domain"] in text.lower())
    good_pdf = not (layout["errors"] or layout.get("poppler_missing"))
    summary = data.get("summary","")
    generic = bool(re.search("motivated|results-driven|passionate|dedicated professional",summary,re.I))
    identity = any(job["role"].lower() in summary.lower() for job in data["experience"])
    summary_score = mean([bool(summary) and not generic,identity,any(contains(t,summary) for t in terms),
                          bool(metrics(summary)),40<=len(summary.split())<=75])
    collaboration = any(re.search(r"team|colleagues|assisted",s,re.I) for s in lines)
    ats = dict(mandatory=25*coverage,responsibility=20*alignment,
               context=15*sum(any(contains(t,s) for s in lines) for t in terms)/len(terms),
               tenure=10*(months>=ann["minimum"]*12),skills=10*sum(contains(t," ".join(skills(data))) for t in terms)/len(terms),
               industry=5*evidence,credentials=2.5*(int(any(e["degree"]=="Bachelor of Science" for e in data["education"]))+
               int(any(c["name"].lower()==ann["domain"]+" fundamentals" for c in data["certifications"]))),pdf=10*good_pdf)
    writing = dict(summary=15*summary_score,impact=20*min(1,impact/3),relevance=15*technical,
                   credibility=10*coverage,clarity=10*mean(6<=len(s.split())<=28 for s in lines),
                   verbs=10*diversity*(1-weak/len(lines)),ownership=5*collaboration+5*(len(data["experience"])>1),
                   format=10*good_pdf/(1+len(layout.get("warnings",[]))))
    projects = [b for item in data["projects"] for b in item["descriptionPoints"]]
    return dict(ats=round(sum(ats.values()),2),writing=round(sum(writing.values()),2),
                ats_components=ats,writing_components=writing,weak_verbs=weak,verb_counts=dict(Counter(verbs)),
                mean_words=round(mean(len(x.split()) for x in lines),1),duplicate_bullets=len(lines)-len(set(lines)),
                generic=generic,identity=identity,summary_words=len(summary.split()),collaboration=collaboration,
                quantified=impact,technical_bullets=len(contextual),project_metrics=sum(bool(metrics(x)) for x in projects),
                project_alignment=sum(x in contextual for x in projects),skill_duplicates=len(skills(data))-len(set(skills(data))),
                hidden=[t for t in found if not contains(t," ".join(skills(data)))],supported=found,
                missing=sorted(set(terms)-set(found)),skill_order=skills(data),pdf_ok=good_pdf)


def assess(row):
    a = row["annotation"]
    months = row["report"]["known_employment_months"]
    old = score(row["original"],a,row["baseline"],months)
    new = score(row["v2"],a,row["layout"],months)
    violations = gate(row["original"],row["v2"])
    issues = []
    if violations: issues.append("factuality")
    if not new["pdf_ok"]: issues.append("layout")
    if row["import_warnings"]: issues.append("import")
    if new["generic"] or not new["identity"]: issues.append("weak summary")
    if new["weak_verbs"]: issues.append("weak verbs")
    if row["layout"].get("warnings"): issues.append("visual review")
    if row["timings_ms"]["total"]>6000: issues.append("slow local")
    matches = row["report"]["requirements"]
    def present(t, support):
        return any((not support or m["status"] in ("explicit","equivalent")) and
                   any(contains(term,t) or contains(t,term) for term in m["requirement"]["alternatives"]) for m in matches)
    predicted = {t for t in a["required"] if present(t,True)}
    truth = set(a["supported"])
    if predicted!=truth: issues.append("semantic matching")
    extracted = sum(present(t,False) for t in a["required"])
    if extracted!=len(a["required"]): issues.append("JD extraction")
    return dict(case=row["case"],domain=a["domain"],years=a["years"],match=a["match"],mode=row["mode"],
                original=old,legacy=None,v2=new,violations=violations,issues=issues,
                passed=not violations and new["pdf_ok"] and not row["import_warnings"],
                tp=len(predicted & truth),predicted=len(predicted),expected=len(truth),extracted=extracted,
                template=row["template"],pages=row["layout"]["pages"],times=row["timings_ms"])


def stats(rows):
    result = {}
    for key in rows[0]["times"]:
        x = sorted(r["times"][key] for r in rows if r["times"][key] is not None)
        if x:
            result[key] = dict(n=len(x),median=median(x),p90=x[ceil(.90*len(x))-1],p95=x[ceil(.95*len(x))-1])
    return result


def report(out, against=None):
    rows = []
    folder = out.parent.parent/"reports"/out.name
    folder.mkdir(exist_ok=True,parents=True)
    review = []
    html = ['''<!doctype html><meta charset="utf-8"><title>Tailor quality lab</title>
    <style>body{font:16px system-ui;background:#f3f7f8;color:#183145;max-width:1180px;margin:36px auto}
    section,details{background:white;padding:18px;margin:12px;border-left:4px solid #05736e}
    summary{cursor:pointer}a{color:#065c82}pre{white-space:pre-wrap}h1{letter-spacing:-1px}</style>
    <h1>Resume Tailor · offline quality lab</h1>''']
    for path in sorted(out.glob("*-*.json")):
        if path.stem.endswith("-original"): continue
        row = json.loads(path.read_text())
        r = assess(row)
        if against:
            prior = against/path.name
            if prior.exists():
                old = assess(json.loads(prior.read_text()))
                r["changes"] = {k:round(r["v2"][k]-old["v2"][k],2) for k in ("ats","writing")}
                r["previous_issues"] = old["issues"]
        rows.append(r)
        for key,layout in (("A",row["baseline"]),("C",row["layout"])):
            if layout.get("pdf"):
                token = hashlib.sha256((key+r["case"]).encode()).hexdigest()[:10]
                review.append([token,r["case"],layout["pdf"]])
        links = " ".join(f'<a href="../../generated_outputs/{out.name}/{x["pdf"]}" download>{label} PDF</a>'
                        for label,x in (("Original",row["baseline"]),("V2",row["layout"])) if x.get("pdf"))
        if r["match"]=="strong":
            links+=f' · <a href="../../generated_outputs/{out.name}/{r["case"]}.png">Preview</a>'
        html.append(f'<details><summary>{r["case"]} · {r["domain"]} · ATS {r["original"]["ats"]} → {r["v2"]["ats"]} · writing {r["original"]["writing"]} → {r["v2"]["writing"]} · {r["times"]["total"]} ms</summary>{links}<pre>'+
                    escape(json.dumps(dict(r,edits=row["edits"],restored=row["restored"],layout=row["layout"]),indent=2))+'</pre></details>')
    if not rows: raise SystemExit("No saved cases")
    groups = {}
    for field in ("domain","years","pages","mode","match"):
        for v in sorted(set(r[field] for r in rows)):
            part = [r for r in rows if r[field]==v]
            groups[f"{field} {v}"] = dict(n=len(part),passed=sum(r["passed"] for r in part),
                writing=round(mean(r["v2"]["writing"] for r in part),2),ats=round(mean(r["v2"]["ats"] for r in part),2),
                total_ms=stats(part)["total"])
    summary_groups = {"first_observed":rows[:1], "remaining":rows[1:]}
    for name, group in summary_groups.items():
        if group:
            groups[name] = stats(group)
    passed = sum(r["passed"] for r in rows)
    summary = dict(n=len(rows),passed=passed,failed=len(rows)-passed,legacy="not authorized",live="not authorized",
        requests=0,input_tokens=0,output_tokens=0,thinking_tokens=0,cost=0,retries=0,rate_limits=0,
        failures=Counter(i for r in rows for i in r["issues"]),timing_ms=stats(rows),
        counts={k:sum(r[k] for r in rows) for k in ("tp","predicted","expected","extracted")})
    html.insert(1,f'<section><a href="scores.csv">Scores CSV</a> · <a href="results.json">Measurements JSON</a> · <a href="blind.zip">Blind review kit</a><p><b>{passed}/{len(rows)} passed the factual, import and PDF checks</b>. Writing scores are automated indicators. Legacy and live generation were not run.<pre>'+escape(json.dumps(summary,indent=2))+'</pre></section><details><summary>Industry, tenure, pages, match and mode</summary><pre>'+escape(json.dumps(groups,indent=2))+'</pre></details>')
    (folder/"index.html").write_text("\n".join(html),encoding="utf8")
    (folder/"results.json").write_text(json.dumps(dict(summary=summary,groups=groups,rows=rows),indent=2))
    with (folder/"scores.csv").open("w",newline="") as file:
        writer=csv.writer(file)
        writer.writerow(["case","industry","years","pass","original ATS","legacy","V2 ATS","original writing","V2 writing","issues","ms"])
        for r in rows:
            writer.writerow([r["case"],r["domain"],r["years"],r["passed"],r["original"]["ats"],"unavailable",r["v2"]["ats"],r["original"]["writing"],r["v2"]["writing"],", ".join(r["issues"]),r["times"]["total"]])
    with (folder/"blind.csv").open("w",newline="") as f, (folder/"key.csv").open("w",newline="") as key:
        writer = csv.writer(f)
        writer.writerow(["blind_id","JD","identity","impact","technical depth","ownership","layout","submit?","notes"])
        for token,case,pdf in sorted(review):
            writer.writerow([token,case])
            csv.writer(key).writerow([token,pdf])
    if all((out/pdf).is_file() for _,_,pdf in review):
        from zipfile import ZipFile, ZIP_DEFLATED
        with ZipFile(folder/"blind.zip","w",compression=ZIP_DEFLATED) as archive:
            archive.write(folder/"blind.csv","blind.csv")
            for token,case,pdf in review:
                archive.write(out/pdf,token+".pdf")
            for case in sorted(set(case for _,case,_ in review)):
                archive.write(out.parent.parent/"job_descriptions"/(case+".txt"),case+".txt")
    print(json.dumps(summary))
