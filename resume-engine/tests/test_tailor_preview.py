import base64
import shutil

import pymupdf
import pytest

from app.services.tailor.contracts import LocalRequest
from app.services.tailor.local import run_local_tailor
from test_tailor_matching import PROFILE


@pytest.mark.skipif(not shutil.which("tectonic"), reason="This check requires a cached Tectonic installation")
def test_real_preview_does_not_lose_content():
    result = run_local_tailor(LocalRequest(
        resumeText=PROFILE, jobDescription="PostgreSQL required. Kafka preferred.",
        templateName="one_column"
    ), None, "synthetic")
    assert result.mode == "local"
    assert result.report.visible_after == 1
    with pymupdf.open(stream=base64.b64decode(result.pdf_base64), filetype="pdf") as pdf:
        text = " ".join(" ".join(page.get_text().split()) for page in pdf)
    for expected in ("maya@example.com", "Example Industries", "35%", "C++", "C#", ".NET",
                     "Practical Systems Design", "2024", "PostgreSQL"):
        assert expected in text
    assert text.index("reduced latency by 35%") < text.index("Maintained project documentation.")
    assert "Kafka" not in text
