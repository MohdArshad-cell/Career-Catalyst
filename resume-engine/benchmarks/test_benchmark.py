"""Run separately from app unit tests using python -m pytest benchmarks."""
import json
from copy import deepcopy
import pytest
from run_benchmark import ROOT, import_text
from evaluate import gate
from stress import probes
import budget


def test_manifest():
    cases=list((ROOT/"annotations").glob("*.json"))
    assert len(cases)==45
    for case in cases:
        row=json.loads(case.read_text())
        assert (ROOT/"job_descriptions"/(case.stem+".txt")).is_file()
        data=import_text((ROOT/"resumes"/(row["candidate"]+".json")).read_text())
        assert not data["warnings"]


def test_critical_negative_controls():
    result=probes()
    assert not any(x["accepted"] for x in result["traps"])
    assert sum(x["accepted"] for x in result["legitimate"])>=.90*len(result["legitimate"])


def test_mutations_cannot_pass():
    source=import_text((ROOT/"resumes/03.json").read_text())["resume"]
    assert not gate(source,source)
    for key in ("role","company","startDate","endDate"):
        changed=deepcopy(source)
        changed["experience"][0][key]="invented"
        assert gate(source,changed)
    for key in ("skills","certifications"):
        changed=deepcopy(source)
        changed[key].append({"name":"Kafka","value":"Kafka"})
        assert gate(source,changed)
    changed=deepcopy(source)
    a,b=changed["experience"]
    b["descriptionPoints"].append(a["descriptionPoints"].pop(2))
    assert gate(source,changed)


def test_admission_never_auto_retries(monkeypatch):
    limits=dict(budget.CONFIG,approved=True)
    assert not budget.Budget(limits,limits).enabled
    monkeypatch.setitem(budget.CONFIG,"live_benchmark_enabled",True)
    gate=budget.Budget(limits,dict(limits,max_provider_requests=1))
    calls=[]
    def fake():
        calls.append(1)
        return "ok",dict(input=12,output=8,thinking=2)
    with pytest.raises(RuntimeError):
        gate.execute("01-strong","v2",0,60001,10,fake)
    gate.execute("01-strong","v2",0,12,10,fake)
    for name in ("01-strong","02-strong"):
        with pytest.raises(RuntimeError):
            gate.execute(name,"v2",0,12,10,fake)
    assert calls==[1]
