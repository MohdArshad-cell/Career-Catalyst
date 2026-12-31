"""Inspect structural merge counts on synthetic fixtures without a provider call."""
import argparse
import base64
import json
from pathlib import Path

from app.services.tailor import generation as g
from app.services.tailor.contracts import TailorRequest
from app.services.tailor.ingest import import_text
from app.services.tailor.service import render


def diagnose(case, proposal=None, *, pdf_path=None):
    profile = import_text(case["resume"])
    if proposal is None:
        proposal = g.Changes.model_validate(case["response"])
    document = g.apply_proposal(*g.prepare(profile, case["job"]), proposal)
    if pdf_path:
        request = TailorRequest(resume_text=case["resume"], job_description=case["job"])
        pdf_path.write_bytes(base64.b64decode(render(document, request)["pdf_base64"]))
    return dict(bullet_edits=document["accepted_edits"], skill_edits=document["skill_edits"],
                summary_updated=document["summary_accepted"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--fixture", type=Path, help="Single anonymized JSON file")
    inputs.add_argument("--case", choices=("java", "data", "mechanical", "financial", "project", "operations"))
    args = parser.parse_args()
    if args.fixture or args.case:
        path = args.fixture or Path(__file__).parent / "tests/tailor_replay.json"
        case = json.loads(path.read_text(encoding="utf-8-sig"))
        if args.case:
            case = case[args.case]
        print(json.dumps(diagnose(case), indent=2, default=lambda s: sorted(s, key=str)))
        return


if __name__ == "__main__":
    main()
