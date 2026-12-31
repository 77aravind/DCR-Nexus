"""PDF, DOCX, PPTX, TXT, and Markdown text & table extraction."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from typing import Any, Dict, List

from docx import Document as DocxDocument
from pptx import Presentation
from pypdf import PdfReader

from backend.core.errors import InvalidInputError


@dataclass(frozen=True)
class ExtractedDocumentResult:
    text: str
    page_count: int
    table_count: int
    metadata: Dict[str, Any]
    extracted_json_bytes: bytes


def _table_to_markdown(rows: List[List[str]]) -> str:
    if not rows:
        return ""
    cleaned = [[cell.replace("\n", " ").strip() for cell in r] for r in rows]
    width = max(len(r) for r in cleaned)
    padded = [r + [""] * (width - len(r)) for r in cleaned]
    header = "| " + " | ".join(padded[0]) + " |"
    sep = "| " + " | ".join(["---"] * width) + " |"
    body = ["| " + " | ".join(r) + " |" for r in padded[1:]]
    return "\n".join([header, sep, *body])


def _decode_text(raw_bytes: bytes) -> tuple[str, str]:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw_bytes.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise InvalidInputError("Unable to decode text document.")


def extract_document_content(raw_bytes: bytes, *, extension: str) -> ExtractedDocumentResult:
    """Extract normalized text and tables from PDF, DOCX, PPTX, TXT, or MD bytes."""
    ext = extension.lower()
    sections: List[str] = []
    page_count = 1
    table_count = 0
    extra_meta: Dict[str, Any] = {}

    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(raw_bytes))
        page_count = len(reader.pages)
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            if txt:
                sections.append(f"[Page {idx}]\n{txt}")
    elif ext == ".docx":
        doc = DocxDocument(io.BytesIO(raw_bytes))
        for para in doc.paragraphs:
            if para.text.strip():
                sections.append(para.text.strip())
        for tbl in doc.tables:
            rows = [[cell.text for cell in row.cells] for row in tbl.rows]
            md_tbl = _table_to_markdown(rows)
            if md_tbl:
                sections.append(md_tbl)
                table_count += 1
        page_count = max(1, len(doc.sections))
    elif ext == ".pptx":
        prs = Presentation(io.BytesIO(raw_bytes))
        page_count = len(prs.slides)
        for idx, slide in enumerate(prs.slides, start=1):
            slide_parts: List[str] = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    txt = shape.text_frame.text.strip()
                    if txt:
                        slide_parts.append(txt)
                if shape.has_table:
                    rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                    md_tbl = _table_to_markdown(rows)
                    if md_tbl:
                        slide_parts.append(md_tbl)
                        table_count += 1
            if slide_parts:
                sections.append(f"[Slide {idx}]\n" + "\n".join(slide_parts))
    elif ext in {".txt", ".md"}:
        text, enc = _decode_text(raw_bytes)
        extra_meta["detected_encoding"] = enc
        if text.strip():
            sections.append(text.strip())
    else:
        raise InvalidInputError(f"Unsupported document extension '{ext}'.")

    combined_text = "\n\n".join(sections).strip()
    if not combined_text:
        raise InvalidInputError("No extractable text found in uploaded document.")

    payload = {
        "extension": ext,
        "page_count": page_count,
        "table_count": table_count,
        "text": combined_text,
    }
    extracted_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    return ExtractedDocumentResult(
        text=combined_text,
        page_count=page_count,
        table_count=table_count,
        metadata=extra_meta,
        extracted_json_bytes=extracted_bytes,
    )
