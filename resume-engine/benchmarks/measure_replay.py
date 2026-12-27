"""Run the staging integration fixture with a mock SDK transport. Print only aggregates."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import json
import sys
from time import perf_counter

import pytest
from run_benchmark import ROOT
from evaluate import stats

sys.path.insert(0,str(ROOT.parent/"tests"))
from test_tailor_pipeline import test_verified_summary_export_cache_revert_and_layout
from test_tailor_edits import test_timeout_does_not_dispatch_a_second_request


def sample():
    stream = StringIO()
    with pytest.MonkeyPatch.context() as patch, redirect_stdout(stream):
        test_verified_summary_export_cache_revert_and_layout(patch)
    results = [float(s.split()[-1]) for s in stream.getvalue().splitlines()
               if s.startswith("fixture elapsed ms")]
    values = dict(zip(["mocked_pdf","cache","new_template","restore","docx"],results,strict=True))
    start = perf_counter()
    test_timeout_does_not_dispatch_a_second_request()
    values["mocked_timeout_test"] = round((perf_counter()-start)*1000,2)
    return {"times":values}


if __name__=="__main__":
    cold = sample()
    warm = [sample() for _ in range(5)]
    print(json.dumps({"first":stats([cold]),"warm":stats(warm)},indent=2))
