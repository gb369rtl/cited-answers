"""Read an uploaded PDF's text in a child process with its own memory and time limits.

The hosted app reads visitors' PDFs. A PDF can be built to exhaust a reader: a small file whose
streams expand to gigabytes (a "zip bomb"), or content that takes minutes to parse. So the text is
extracted here, in a separate process that caps its own address space and CPU time before it reads a
byte, with pypdf's decompression limits lowered as well. If the file breaks either limit, only this
process dies, and the visitor is told the file could not be read within the limits.

    python -m cited_answers.pdfwork MEMORY_BYTES CPU_SECONDS MAX_PAGES MAX_CHARS [.docx|.xlsx|.csv] < file

It writes one JSON object: {"text", "pages", "title"} or {"error": "<a reason a person can act on>"}.
Nothing is written to disk. Word, Excel and CSV files (office.py) are read the same way, since a .docx or an .xlsx is
a zip archive that can be built to unpack to gigabytes, and its XML to expand; the fifth argument names the type.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass

# pypdf's limits for one stream, lowered from 75 MB: no honest document's text needs more than this.
STREAM_LIMIT = 20_000_000


@dataclass(frozen=True)
class PdfLimits:
    memory_bytes: int = 256_000_000  # the child's whole address space, Python included
    cpu_seconds: int = 20
    wall_seconds: float = 40.0
    max_pages: int = 300
    max_chars: int = 250_000


def read_isolated(data: bytes, limits: PdfLimits = PdfLimits(), kind: str = ".pdf"
                  ) -> tuple[str, list[tuple[int, int, int]], str | None]:
    """The PDF's (or `kind`'s: .docx, .xlsx, .csv) text, pages and title, read in a child process. Raises ValueError with a
    reason a person can act on."""
    cmd = [sys.executable, "-I", "-m", "cited_answers.pdfwork", str(limits.memory_bytes), str(limits.cpu_seconds),
           str(limits.max_pages), str(limits.max_chars), kind]
    try:
        done = subprocess.run(cmd, input=data, capture_output=True, timeout=limits.wall_seconds, check=False)
    except subprocess.TimeoutExpired:
        raise ValueError("took too long to read; it may be built to exhaust a reader") from None
    try:
        out = json.loads(done.stdout or b"{}")
    except json.JSONDecodeError:
        out = {}
    if done.returncode != 0 or not out:
        raise ValueError("could not be read within this server's memory and time limits; it may be built to exhaust a reader")
    if "error" in out:
        raise ValueError(out["error"])
    return out["text"], [tuple(p) for p in out["pages"]], out["title"]


def main(argv: list[str]) -> int:
    import resource

    memory, cpu, pages, chars = (int(a) for a in argv[:4])
    kind = argv[4] if len(argv) > 4 else ".pdf"
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))  # it has no reason to write a file
    data = sys.stdin.buffer.read()
    if kind != ".pdf":
        # openpyxl uses numpy when it can import it, and numpy's OpenBLAS reserves more address space than this child
        # may have; the cells need no numpy, so it is kept out.
        sys.modules["numpy"] = None  # type: ignore[assignment]
        from .office import READERS, office_text

        if kind not in READERS:
            sys.stdout.write(json.dumps({"error": "is not a file type read here"}))
            return 0
        try:
            text, title, _ = office_text("upload" + kind, data, chars)
            out = {"text": text, "pages": [], "title": title}
        except ValueError as exc:
            out = {"error": str(exc)}
        except MemoryError:
            out = {"error": "needs more memory to read than this server allows; it may be built to exhaust a reader"}
        except RecursionError:
            out = {"error": "is nested too deeply to read"}
        sys.stdout.write(json.dumps(out))
        return 0

    from pypdf import overwrite_configuration

    overwrite_configuration(zlib_maximum_output_length=STREAM_LIMIT, lzw_maximum_output_length=STREAM_LIMIT,
                            run_length_maximum_output_length=STREAM_LIMIT, brotli_maximum_output_length=STREAM_LIMIT,
                            maximum_declared_stream_length=STREAM_LIMIT, array_based_stream_maximum_output_length=STREAM_LIMIT,
                            stream_decoding_work_maximum_length=3 * STREAM_LIMIT, image_maximum_buffer_size=STREAM_LIMIT,
                            jbig2dec_binary=None)

    from .ingest import pdf_text

    try:
        text, spans, title = pdf_text(data, max_pages=pages, max_chars=chars)
        out = {"text": text, "pages": spans, "title": title}
    except ValueError as exc:
        out = {"error": str(exc)}
    except MemoryError:
        out = {"error": "needs more memory to read than this server allows; it may be built to exhaust a reader"}
    except RecursionError:
        out = {"error": "is nested too deeply to read"}
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
