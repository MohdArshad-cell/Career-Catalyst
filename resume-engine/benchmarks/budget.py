"""Fail-closed admission for an approved synthetic benchmark session."""
from threading import Lock
import json
from pathlib import Path

CONFIG = json.loads(Path(__file__).with_name("benchmark_config.json").read_text())
KEYS = ("max_provider_requests","max_total_input_tokens","max_total_output_tokens")


class Budget:
    def __init__(self, approval, available):
        self.remaining = [min(CONFIG[key], approval.get(key,0), available.get(key,0)) for key in KEYS]
        self.enabled = CONFIG["live_benchmark_enabled"] and approval.get("approved") is True
        self.lock = Lock()
        self.used = set()
        self.events = []

    def execute(self, case, variant, stage, input_bound, output_bound, operation):
        if not self.enabled or "/" in case or "\\" in case or not Path(__file__).with_name("annotations").joinpath(case+".json").is_file():
            raise PermissionError("No approval or fixture")
        if variant not in ("v2","legacy") or stage not in range(1 if variant=="v2" else 3):
            raise ValueError("Invalid stage")
        with self.lock:
            key = (case,variant,stage)
            bounds = (1,input_bound,output_bound)
            if not self.enabled or key in self.used or any(type(n)!=int or n<=0 or n>left for n,left in zip(bounds,self.remaining)):
                raise RuntimeError("Duplicate attempt or exhausted budget")
            self.used.add(key)
            self.remaining = [left-n for left,n in zip(self.remaining,bounds)]
            event = dict(case=case,variant=variant,stage=stage,status="unknown")
            self.events.append(event)
            try:
                result, usage = operation()
                event.update(usage)
                if usage["input"]>input_bound or usage["output"]+usage["thinking"]>output_bound:
                    raise RuntimeError("Provider exceeded reservation")
                return result
            except Exception:
                self.enabled = False
                raise


def preflight(limit):
    count = min(limit or 6,6)
    calls = count + 3*min(count,3)
    print("Requested ceiling",calls,"requests,",min(60000,calls*4000),"input and",calls*1500,
          "output tokens including thinking. Project limits, prices and authorization unverified.")
    raise SystemExit("Live dispatch locked. No provider requests made.")
