# 1. Use the modern, slim Python base image
FROM python:3.11-slim AS app-runtime

# 2. Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# 3. Set the working directory
WORKDIR /app

# 4. Install a STATICALLY LINKED Tectonic (musl) to bypass ALL C-library crashes!
# This script auto-detects if you are on a Mac (aarch64) or Render (x86_64)
# and downloads the standalone version that doesn't need external libssl or fontconfig.
RUN apt-get update && apt-get install -y \
    curl \
    ca-certificates \
    fontconfig \
    --no-install-recommends \
    && ARCH=$(uname -m) \
    && if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "arm64" ]; then \
         TARGET="aarch64-unknown-linux-musl"; \
       else \
         TARGET="x86_64-unknown-linux-musl"; \
       fi \
    && curl -sL "https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%400.15.0/tectonic-0.15.0-${TARGET}.tar.gz" | tar -xz -C /usr/local/bin \
    && apt-get remove -y curl \
    && apt-get autoremove -y \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Pre-cache ALL heavy Tectonic packages used by templates to prevent runtime downloads
RUN printf '%s\n' '\documentclass{article}\usepackage{fontawesome5}\usepackage{hyperref}\usepackage{titlesec}\usepackage{enumitem}\usepackage{geometry}\usepackage{tabularx}\usepackage{color}\usepackage{latexsym}\begin{document}\faGithub Hello\end{document}' > dummy.tex \
    && tectonic dummy.tex \
    && rm dummy.tex dummy.pdf

# 5. Copy and install Python requirements
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt


# XeTeX uses this font for currency glyphs missing from the default TeX fonts.
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && fc-cache -f && rm -rf /var/lib/apt/lists/*

# Keep downloads and offline checks cached across API, prompt and parser edits.
COPY app/templates/ ./app/templates/
COPY app/generator.py ./app/
COPY app/services/latex_validator.py ./app/services/
COPY app/services/tailor/telemetry.py app/services/tailor/layout.py app/services/tailor/links.py app/services/tailor/export_checks.py app/services/tailor/pdf_health.py ./app/services/tailor/

# Prewarm the exact template packages, then verify each template works offline.
RUN tectonic --version && python -m app.services.tailor.pdf_health --prewarm

# 7. Create a non-root user for security
RUN python -c "from app.generator import ResumeGenerator; ResumeGenerator().render_preview('cover_letter', {'candidate_name':'Example Candidate', 'candidate_contact':{'email':'fixture@example.org','linkedin':'Example','phone':'000'}, 'sign_off':'Regards', 'date':'January', 'body_paragraphs':['Example text']}, prewarm=True)"
RUN python -c "from app.generator import ResumeGenerator; ResumeGenerator().render_preview('letter_editor', {'name':'Example','contacts':[{'label':'Email','url':'mailto:fixture@example.org'}],'date':'January','spacing':10,'paragraphs':['Example']}, prewarm=True)"
RUN useradd -m appuser && chown -R appuser:appuser /app /tmp/resume_generator

# FIX: Copy the Tectonic package cache from root to appuser so it doesn't redownload on every run!
RUN mkdir -p /home/appuser/.cache && \
    cp -r /root/.cache/Tectonic /home/appuser/.cache/Tectonic && \
    chown -R appuser:appuser /home/appuser/.cache

USER appuser
ENV COVER_LETTER_OFFLINE=true

# Exercise the same cache and permissions used by request workers.
RUN --network=none python -m app.services.tailor.pdf_health
COPY --chown=appuser:appuser ./app ./app

# Check the actual letter fonts, Unicode, links and export verifiers as the runtime user.
RUN --network=none python -c "from app.services.letter_export import export, letter_header; \
    result = export(letter_header(dict(name='Renée García', email='qa_team@example.org', github='github.com/example')), \
    'Dear Hiring Manager,\nI’m interested in C++ & C# — 25%.\nSincerely,\nRenée García'); \
    assert result.get('pdf_base64') and result.get('docx_base64'), result.get('export_error_code', 'docx_export_failed')"

# 9. Command to run your application
CMD sh -c "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000}"

# Optional image for the isolated OCR subprocess. The default build stays unchanged.
FROM app-runtime AS ocr-worker
USER root
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
USER appuser

FROM app-runtime AS production

# 8. Expose the port your app runs on
EXPOSE 10000
