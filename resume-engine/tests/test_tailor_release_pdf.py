import subprocess
from pathlib import Path

import pytest

from app import generator
from app.services.tailor.pdf_health import CAPACITY, probe


@pytest.mark.parametrize("template", list(CAPACITY))
@pytest.mark.parametrize("pages", [1, 2, 3])
def test_release_templates(template, pages):
    assert probe(template, pages) == pages


@pytest.mark.parametrize("failure,code", [
    (subprocess.TimeoutExpired("compiler", 10), "compiler_timeout"),
    (subprocess.CalledProcessError(1, "compiler", stderr=b"not found: private"), "cache_incomplete"),
    (subprocess.CalledProcessError(1, "compiler", stderr=b"font private"), "font_unavailable"),
])
def test_compiler_failures_are_bounded_and_private(monkeypatch, failure, code):
    directories = []
    def fail(args, **kwargs):
        assert "--only-cached" in args and "--untrusted" in args
        assert kwargs["timeout"] == 10
        directories.append(Path(kwargs["cwd"]))
        raise failure
    monkeypatch.setenv("TAILOR_COMPILER_TIMEOUT_SECONDS", "invalid")
    monkeypatch.setattr(generator.subprocess, "run", fail)
    monkeypatch.setattr(generator.shutil, "which", lambda cmd: cmd)
    with pytest.raises(generator.PreviewError) as exc:
        generator.ResumeGenerator()._compile_preview("sensitive", False)
    assert str(exc.value) == code
    assert len(directories) == 1 and not directories[0].exists()
