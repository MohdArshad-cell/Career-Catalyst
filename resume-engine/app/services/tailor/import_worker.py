"""Run native PDF extraction away from the web worker with a bounded deadline."""
import json
from pathlib import Path
from subprocess import PIPE, TimeoutExpired, run
import sys
from threading import BoundedSemaphore

from .ingest import import_file, MAX_BYTES

PDF_WORKERS = BoundedSemaphore(2)
APP_ROOT = Path(__file__).resolve().parents[3]


def extract_document(data, extension="pdf", *, ocr=False):
    if not PDF_WORKERS.acquire(timeout=1):
        raise ValueError("PDF import is busy. Retry or paste the resume text.")
    try:
        arguments = [sys.executable, "-m", "app.services.tailor.import_worker", extension]
        if ocr:
            arguments.append("ocr")
        process = run(arguments, cwd=APP_ROOT, input=data, stdout=PIPE, stderr=PIPE,
                      timeout=24 if ocr else 12)
    except TimeoutExpired:
        raise ValueError("PDF extraction timed out. Paste the resume text or use a smaller file.") from None
    finally:
        PDF_WORKERS.release()
    if process.returncode != 0:
        raise ValueError("The PDF could not be extracted safely.")
    result = json.loads(process.stdout)
    if "error" in result:
        raise ValueError(result["error"])
    return result


def extract_pdf(data):
    return extract_document(data)


def main():
    if sys.platform == "linux":
        from resource import RLIMIT_AS, RLIMIT_CPU, setrlimit
        setrlimit(RLIMIT_AS, (768 * 1024 * 1024, 768 * 1024 * 1024))
        setrlimit(RLIMIT_CPU, (8, 10))
    data = sys.stdin.buffer.read(MAX_BYTES + 1)
    try:
        extension = sys.argv[1] if len(sys.argv) >= 2 else "pdf"
        ocr = sys.argv[2:] == ["ocr"]
        result = import_file(f"resume.{extension}", data, advanced=True, ocr=ocr)
        result["facts"] = [fact.model_dump() for fact in result["facts"]]
    except (RuntimeError, ValueError, MemoryError):
        result = {"error": "The PDF could not be extracted. Check the page limit and file integrity."}
    sys.stdout.write(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
