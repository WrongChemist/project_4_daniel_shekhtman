"""
file_reader.py
Extracts plain text from uploaded CV files (.txt, .pdf, .docx).
"""

import io
from pathlib import Path
from typing import Optional

from utils.logger import get_logger

log = get_logger(__name__)


def extract_text(filename: str, file_bytes: bytes) -> Optional[str]:
    """
    Extract plain text from a file based on its extension.
    Returns None if extraction fails.
    """
    suffix = Path(filename).suffix.lower()

    if suffix == ".txt":
        return _read_txt(file_bytes)
    elif suffix == ".pdf":
        return _read_pdf(file_bytes)
    elif suffix in (".docx", ".doc"):
        return _read_docx(file_bytes)
    else:
        log.warning("Unsupported file type: %s", suffix)
        return _read_txt(file_bytes)  # try as plain text


def _read_txt(file_bytes: bytes) -> str:
    """Decode bytes as UTF-8 text."""
    return file_bytes.decode("utf-8", errors="replace")


def _read_pdf(file_bytes: bytes) -> Optional[str]:
    """Extract text from PDF using pdfplumber."""
    try:
        import pdfplumber

        pages_text = []
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    pages_text.append(text)

        full_text = "\n\n".join(pages_text)
        log.info("PDF extracted: %d pages, %d chars", len(pages_text), len(full_text))
        return full_text if full_text.strip() else None

    except ImportError:
        log.error("pdfplumber not installed. Run: pip install pdfplumber")
        return None
    except Exception as exc:
        log.error("PDF extraction failed: %s", exc)
        return None


def _read_docx(file_bytes: bytes) -> Optional[str]:
    """Extract text from DOCX using python-docx."""
    try:
        from docx import Document

        doc = Document(io.BytesIO(file_bytes))
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        full_text = "\n".join(paragraphs)
        log.info("DOCX extracted: %d paragraphs, %d chars", len(paragraphs), len(full_text))
        return full_text if full_text.strip() else None

    except ImportError:
        log.error("python-docx not installed. Run: pip install python-docx")
        return None
    except Exception as exc:
        log.error("DOCX extraction failed: %s", exc)
        return None
