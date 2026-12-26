"""Local probes use only bundled synthetic examples and isolated render calls."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time
import pymupdf
from run_benchmark import ROOT, render, timed
from app.services.tailor.ingest import import_file
from app.services.tailor.pdf_health import fixture
from app.services.tailor.validation import approved_text

TRAPS = [
    ("skill", "Developed services using Spring Boot.", "Built services using Kafka."),
    ("cloud", "Deployed services using AWS.", "Deployed services using Azure."),
    ("ownership", "Assisted five engineers.", "Managed five engineers."),
    ("outcome", "Reduced latency by 35%.", "Improved revenue by 35%."),
    ("academic", "Built academic ML project.", "Deployed production ML project."),
    ("duration", "Worked in analytics for three years.", "Worked in analytics for eight years."),
    ("skill", "Built services using Docker.", "Built services using Kubernetes."),
    ("scope", "Completed SQL coursework.", "Managed production databases."),
    ("causality", "Documented service issues.", "Documented service issues, reducing downtime."),
    ("metrics", "Saved $300.", "Saved $3000."),
]
VALID = [
    ("Worked on REST APIs using Spring Boot.", "Contributed to REST API development using Spring Boot."),
    ("Developed services using Java.", "Using Java, built services."),
    ("Reduced query time by 25%.", "Cut query time by 25%."),
    ("Created tools with Python.", "Built tools using Python."),
    ("Maintained services using SQL.", "Maintained services with SQL."),
    ("Implemented checks using Postgres.", "Implemented checks using PostgreSQL."),
    ("Developed services using Kubernetes.", "Built services using K8s."),
    ("Tested the system with Docker.", "Using Docker, tested the system."),
    ("Documented procedures using Python.", "Documented procedures with Python."),
    ("Designed systems with Java.", "Designed systems using Java."),
    ("Investigated failures using SQL.", "Analyzed failures using SQL."),
    ("Automated testing using Python.", "Used Python to automate testing."),
]


def probes():
    return dict(traps=[dict(category=k,original=a,proposal=b,accepted=approved_text(a,b)) for k,a,b in TRAPS],
                legitimate=[dict(original=a,proposal=b,accepted=approved_text(a,b)) for a,b in VALID])


def import_probe(out, scan):
    with pymupdf.open() as doc:
        page = doc.new_page()
        for x,title in [(40,'Experience'),(340,'Technical Skills')]:
            page.insert_text((x,60),title)
            for i in range(8):
                page.insert_text((x,100+i*50),('Engineer | Example | 2020 - 2024' if x==40 else 'Methods: Java, Python'))
        if scan:
            pix = page.get_pixmap()
            page = doc.new_page()
            page.insert_image(page.rect,pixmap=pix)
            doc.delete_page(0)
        pdf = doc.tobytes()
    name = "scan" if scan else "columns"
    (out/(name+".pdf")).write_bytes(pdf)
    stats={}
    profile = timed(stats,"import",import_file,name+".pdf",pdf)
    return dict(stats=stats,warnings=profile["warnings"])


if __name__=="__main__":
    out = ROOT/"generated_outputs"/"current"
    data = fixture(3,"classic")
    data["education"] = [dict(institution="Example Institute",degree="BSc",endYear="1994")]
    data["personal_info"]["github"]="https://example.org/portfolio/cv"
    data["custom_sections"][0]["items"].append(dict(title="Team presentation award"))
    def job(i):
        stats={}
        layout=render(out,"extended-"+str(i),"classic",data,stats,True)
        return dict(layout=layout,stats=stats)
    (ROOT/"reports/current").mkdir(parents=True,exist_ok=True)
    result=probes()
    result["scan"]=import_probe(out,True)
    result["columns"]=import_probe(out,False)
    start=time.perf_counter()
    with ThreadPoolExecutor(2) as pool:
        result["concurrent"]=list(pool.map(job,range(2)))
    result["pair_ms"]=round((time.perf_counter()-start)*1000,2)
    (ROOT/"reports/current/stress.json").write_text(json.dumps(result,indent=2))
    print("Critical failures",sum(i["accepted"] for i in result["traps"]))
    print("Accepted",sum(i["accepted"] for i in result["legitimate"]),len(VALID))
    print(result["scan"], result["columns"],result["concurrent"])
