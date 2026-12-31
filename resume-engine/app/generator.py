import os
import json
from app.services.tailor import telemetry
import subprocess
import uuid
import re
import tempfile
import shutil
import sys
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import urlsplit
from app.services.tailor.links import web_target, valid_destination, destinations
from functools import lru_cache
from jinja2 import Environment, FileSystemLoader, pass_context
from app.services.tailor.layout import CAPACITY

from app.services.latex_validator import validate_and_fix_latex


# ==========================================
# LATEX ESCAPING — SINGLE PASS (FIXES DOUBLE-ESCAPING BUG)
# ==========================================
# Pre-computed translation table for O(1) per-character escaping
_LATEX_ESCAPE_TABLE = str.maketrans({
    '&': r'\&',
    '%': r'\%',
    '$': r'\$',
    '#': r'\#',
    '_': r'\_',
    '{': r'\{',
    '}': r'\}',
    '~': r'\textasciitilde{}',
    '^': r'\textasciicircum{}',
})

# Unicode normalization map
_UNICODE_NORMALIZE = {
    '\u201c': '``',     # Left double quote
    '\u201d': "''",     # Right double quote
    '\u2018': "`",      # Left single quote
    '\u2019': "'",      # Right single quote
    '\u2014': '---',    # Em dash
    '\u2013': '--',     # En dash
    '\u2022': '-',      # Bullet
    '\u2026': '...',    # Ellipsis
}


def escape_latex(text):
    """
    Single-pass LaTeX escaping that also converts **bold** markers to \\textbf{}.
    This is the ONLY place escaping should happen — data should arrive as clean plaintext.
    """
    if not isinstance(text, str):
        return text
    
    # 0. Strip None/null/n/a literals
    if text.strip().lower() in ['none', 'n/a', 'null', '']:
        return ''

    # 1. Normalize Unicode characters first
    for char, replacement in _UNICODE_NORMALIZE.items():
        text = text.replace(char, replacement)

    # 2. Convert **bold** markers to \textbf{} BEFORE escaping
    #    Split on **...** to separate bold from non-bold parts
    parts = re.split(r'\*\*(.*?)\*\*', text)
    escaped_parts = []
    for i, part in enumerate(parts):
        if i % 2 == 1:
            # Bold content — escape it, then wrap in \textbf{}
            escaped = _escape_chars(part)
            escaped_parts.append(f'\\textbf{{{escaped}}}')
        else:
            # Normal content — just escape
            escaped_parts.append(_escape_chars(part))
    
    return ''.join(escaped_parts)


def _escape_chars(text: str) -> str:
    """Escape LaTeX special characters. Pure character replacement, no bold handling."""
    # Protect existing LaTeX commands (e.g., \textbf already in text)
    # This handles the edge case where pre-existing \textbf{} comes through
    placeholder = "XYZBOLDMASKXYZ"
    text = text.replace(r'\textbf{', placeholder)
    
    # Escape backslashes first (before other replacements add backslashes)
    text = text.replace('\\', r'\textbackslash{}')
    # Restore the placeholder (which was before backslash escaping)
    text = text.replace('XYZTEXTBACKSLASHMASKXYZ', r'\textbackslash{}')

    # Apply the fast translation table for single-char escapes
    text = text.translate(_LATEX_ESCAPE_TABLE)
    
    # Restore protected \textbf commands
    text = text.replace(placeholder, r'\textbf{')
    
    return text


# Alias for backward compatibility — templates use both filter names
safe_latex = escape_latex


def safe_url(url) -> str:
    """Normalize a web URL for LaTeX \\href{} without duplicating https://."""
    if not isinstance(url, str):
        return ''
    url = url.strip()
    if not url or url.lower() in ['none', 'n/a', 'null']:
        return ''
    if not re.match(r'^https?://', url, flags=re.IGNORECASE):
        url = f'https://{url}'
    return url.replace('%', r'\%').replace('#', r'\#')


PREVIEW_COMPILERS = BoundedSemaphore(2)


class PreviewError(RuntimeError):
    """A safe diagnostic code, without compiler output or candidate content."""
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def preview_symbols():
    # Tectonic's default TeX fonts lack the rupee sign. Use a fixed platform
    # font for currency only, keeping all candidate text outside TeX commands.
    font = "Arial" if sys.platform in {"win32", "darwin"} else "DejaVu Sans"
    return {ord(symbol): r'{\font\currencysymbol="' + font + r'" at 10pt\currencysymbol\char"'
            + f"{ord(symbol):04X}" + "}" for symbol in "\u20b9\u20ac\u00a3"}


def compiler_timeout():
    try:
        return max(3, min(20, int(os.getenv("TAILOR_COMPILER_TIMEOUT_SECONDS", "10"))))
    except ValueError:
        return 10


@lru_cache(maxsize=4)
def preview_environment(template_dir):
    """Cache Jinja templates only. Candidate data and emphasis stay in the render context."""
    escapes = {**_LATEX_ESCAPE_TABLE, **preview_symbols()}

    def plain(text):
        if not isinstance(text, str):
            return text
        # Prevent TeX from merging literal hyphens (e.g. CLI flags) into dash glyphs.
        escaped = r"\textbackslash{}".join(piece.translate(escapes) for piece in text.split("\\"))
        return re.sub(r"-(?=-)", "-{}", escaped)

    @pass_context
    def emphasize(context, text, kind):
        emphasis = context.get('emphasis')
        if not emphasis or not isinstance(text, str):
            return plain(text)
        return "".join(r"\textbf{" + plain(part) + "}" if bold else plain(part)
                       for part, bold in emphasis.runs(text, kind))

    def url_target(value):
        if not value:
            return ""
        url = value if value.startswith("mailto:") and valid_destination(value) else web_target(value)
        return url.replace("%", r"\%").replace("#", r"\#").replace("&", r"\&")

    environment = ResumeGenerator(template_dir).env
    environment.finalize = lambda value: '' if value is None else value
    environment.filters.update(escape_tex=plain, safe_tex=plain, safe_url=url_target,
                               email_target=plain, emphasize_tex=emphasize)
    return environment


class ResumeGenerator:
    def __init__(self, template_dir=None):
        if template_dir is None:
            template_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
        self.template_dir = template_dir
        self.env = Environment(
            loader=FileSystemLoader(self.template_dir),
            block_start_string='\\BLOCK{',
            block_end_string='}',
            variable_start_string='\\VAR{',
            variable_end_string='}',
            comment_start_string='\\#{',
            comment_end_string='}',
            trim_blocks=True,
            autoescape=False,
        )
        self.env.filters['escape_tex'] = escape_latex
        self.env.filters['safe_tex'] = safe_latex
        self.env.filters['emphasize_tex'] = lambda text, kind: escape_latex(text)
        self.env.filters['safe_url'] = safe_url
        self.env.filters['email_target'] = lambda value: value

        self.temp_dir = os.path.join(tempfile.gettempdir(), "resume_generator")
        os.makedirs(self.temp_dir, exist_ok=True)

        # Using Tectonic which must be installed in the system PATH
        self.compiler_cmd = "tectonic"

    def render_preview(self, template_name: str, data: dict, *, compact=False, prewarm=False, emphasis=None):
        """Compile structured text with bounded, offline Tectonic execution."""
        environment = preview_environment(self.template_dir)
        plain = environment.filters["escape_tex"]
        url_target = environment.filters["safe_url"]
        template = environment.get_template(f"{template_name}/{template_name}.tex")
        source = telemetry.timed("template", template.render, resume_data=data, emphasis=emphasis)
        contact = data.get("personal_info") or {}
        values = []
        links = data.get("extra_links", [])
        if not contact.get("fullName"):
            values = [plain(contact[key]) for key in ("address", "phone") if contact.get(key)]
            links = destinations(data)
        for url in links:
            if valid_destination(url):
                label = urlsplit(url).hostname or url[7:]
                values.append(r"\href{" + url_target(url) + r"}{\underline{" + plain(label) + "}}")
        if values:
            header = r"\begin{center}\small " + " $|$ ".join(values) + r"\end{center}"
            source = source.replace(r"\begin{document}", r"\begin{document}" + "\n" + header, 1)
        # Leave room to break long technical terms and discourage single-line page breaks.
        if template_name != "cover_letter":
            source = source.replace(r"\begin{document}", r"\begin{document}" + "\n"
                                    + r"\emergencystretch=2em\clubpenalty=10000\widowpenalty=10000", 1)
        if data.get("source_sections"):
            blocks = []
            for section in data["source_sections"]:
                blocks.append(r"\section*{" + plain(section["heading"]) + "}")
                for line in section["lines"]:
                    formatted = environment.filters["emphasize_tex"]({"emphasis": emphasis}, line, "bullet")
                    blocks.append(r"\noindent " + formatted + r"\par")
            source = source.replace(r"\end{document}", "\n".join(blocks) + "\n" + r"\end{document}")
        # The letter has no cross-references, bookmarks or page totals.
        single_pass = template_name in CAPACITY or template_name == "letter_editor"
        if single_pass and r"\section{" in source:
            # Hyperref normally reads outlines from the previous run's .out file.
            source = source.replace(r"\begin{document}", "\\usepackage{bookmark}\n\\begin{document}", 1)
        if compact:
            source = self.compact_source(source)
        return self.compile_preview(source, prewarm, single_pass=single_pass)

    @staticmethod
    def compact_source(source):
        return source.replace(
            r"\begin{document}", r"\begin{document}" + "\n" + r"\setlength{\parskip}{0pt}"
            + "\n" + r"\setlist{itemsep=0pt,topsep=2pt}", 1
        )

    def compile_preview(self, source, prewarm=False, *, single_pass=False):
        if not telemetry.timed("compiler_wait", PREVIEW_COMPILERS.acquire, timeout=2):
            raise PreviewError("compiler_busy")
        try:
            return self._compile_preview(source, prewarm, single_pass)
        finally:
            PREVIEW_COMPILERS.release()

    def _compile_preview(self, source, prewarm, single_pass):
        if not shutil.which(self.compiler_cmd):
            raise PreviewError("compiler_unavailable")
        with tempfile.TemporaryDirectory(prefix="tailor-preview-") as directory:
            path = Path(directory)
            (path / "resume.tex").write_text(source, encoding="utf-8")
            telemetry.count("renders")
            command = [self.compiler_cmd, "--untrusted"]
            if single_pass:
                command.extend(["--reruns", "0"])
            if not prewarm:
                command.append("--only-cached")
            try:
                completed = telemetry.timed("compile", subprocess.run, [*command, "resume.tex"],
                                            check=True, capture_output=True, cwd=path,
                                            timeout=120 if prewarm else compiler_timeout())
            except subprocess.TimeoutExpired:
                raise PreviewError("compiler_timeout") from None
            except subprocess.CalledProcessError as error:
                diagnostic = (error.stderr or b"").lower()
                if b"font" in diagnostic:
                    raise PreviewError("font_unavailable") from None
                if any(key in diagnostic for key in (b"cached", b"bundle", b"checksum", b"not found")):
                    raise PreviewError("cache_incomplete") from None
                raise PreviewError("compilation_failed") from None
            if b"missing character:" in completed.stderr.lower():
                raise PreviewError("missing_glyph")
            output = path / "resume.pdf"
            if not output.exists() or not (pdf := output.read_bytes()).startswith(b"%PDF-"):
                raise PreviewError("invalid_pdf")
            return source, pdf

    def generate(self, template_name: str, data: dict):
        session_id = str(uuid.uuid4())
        output_dir = os.path.join(self.temp_dir, session_id)
        os.makedirs(output_dir, exist_ok=True)

        # 1. Compile the TeX string in memory
        main_tex_filename = f"{template_name}.tex"
        template = self.env.get_template(f"{template_name}/{main_tex_filename}")
        latex_source = template.render(resume_data=data)

        # 2. PRE-COMPILATION VALIDATION — catch errors before Tectonic
        latex_source = validate_and_fix_latex(latex_source)

        # 3. Write ONLY the .tex file required for the compiler
        tex_filepath = os.path.join(output_dir, "resume.tex")
        with open(tex_filepath, 'w', encoding='utf-8') as f:
            f.write(latex_source)

        # 4. Run Tectonic
        offline_letter = template_name == "cover_letter" and os.getenv("COVER_LETTER_OFFLINE") == "true"
        cmd = [self.compiler_cmd, *(["--only-cached"] if offline_letter else []), "resume.tex"]
        
        def run_compiler():
            telemetry.count("renders")
            subprocess.run(cmd, check=True, capture_output=True, text=True, cwd=output_dir)

        try:
            run_compiler()
        except subprocess.CalledProcessError as e:
            err_output = e.stderr or e.stdout
            
            if offline_letter:
                raise RuntimeError("Offline cover letter compilation failed. Verify the image cache.") from None

            # Detect corrupted package cache (timeout or truncated file)
            if "File ended while scanning use of" in err_output or "downloading" in err_output.lower():
                print("⚠️ Detected Tectonic cache corruption. Wiping cache and retrying...")
                cache_dirs = [
                    os.path.expanduser("~/.cache/Tectonic"),
                    os.path.expanduser("~/Library/Caches/Tectonic"),
                    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Tectonic"),
                ]
                for cdir in cache_dirs:
                    if cdir and os.path.exists(cdir):
                        try:
                            shutil.rmtree(cdir)
                            print(f"✅ Cleared corrupted Tectonic cache at: {cdir}")
                        except Exception as wipe_err:
                            print(f"❌ Failed to clear cache at {cdir}: {wipe_err}")
                
                # Retry compilation once after clearing cache
                try:
                    run_compiler()
                except subprocess.CalledProcessError as retry_e:
                    raise RuntimeError(f"LaTeX Error (After Cache Wipe): {retry_e.stderr or retry_e.stdout}")
            else:
                print("--- ❌ LATEX COMPILATION FAILED ---")
                if telemetry.active.get() is None:
                    print("STDOUT:", e.stdout)
                    print("STDERR:", e.stderr)
                raise RuntimeError(f"LaTeX Error: {err_output}")
        except FileNotFoundError:
            raise RuntimeError("Tectonic is not installed or not in system PATH.")

        pdf_filepath = os.path.join(output_dir, "resume.pdf")
        if not os.path.exists(pdf_filepath):
            raise FileNotFoundError("PDF generation failed, file not found.")

        # 5. Return ONLY what FastAPI needs to serve the file and nuke the folder
        return {
            "pdf_path": pdf_filepath,
            "session_dir": output_dir
        }
