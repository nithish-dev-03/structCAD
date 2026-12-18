from pathlib import Path

from app.document_processors.base import ParsedDocumentResult

ALLOWED_EXTENSIONS = {
    ".pdf",
    ".dwg",
    ".dxf",
    ".sdi",
    ".xlsx",
    ".xls",
    ".csv",
    ".docx",
    ".png",
    ".jpg",
    ".jpeg",
}


def validate_file_magic_and_extension(file_path: Path, filename: str) -> tuple[bool, str | None]:
    """Validate uploaded file beyond filename/MIME header using magic bytes and extension."""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return False, f"Unsupported file extension '{ext}'."

    with file_path.open("rb") as f:
        header = f.read(256)

    if len(header) == 0:
        return False, "Uploaded file is empty."

    if ext == ".pdf" and not header.startswith(b"%PDF"):
        return False, "File extension is .pdf, but file signature is not a valid PDF."
    if ext in {".xlsx", ".docx"} and not header.startswith(b"PK\x03\x04"):
        return False, f"File extension is {ext}, but OOXML ZIP container header is missing."
    if ext == ".png" and not header.startswith(b"\x89PNG\r\n\x1a\n"):
        return False, "File extension is .png, but PNG signature is invalid."
    if ext in {".jpg", ".jpeg"} and not header.startswith(b"\xff\xd8\xff"):
        return False, "File extension is JPEG, but JPEG SOI marker is missing."
    if ext == ".sdi" and b"\x00" in header:
        return False, "File extension is .sdi, but binary NUL bytes were detected."

    return True, None


def classify_document(filename: str, parsed: ParsedDocumentResult) -> str:
    """Deterministic engineering document classifier with provenance-safe heuristics."""
    name = filename.lower()
    text = parsed.extracted_text.lower()

    if parsed.category_hint == "bar_bending_schedule" or "bbs" in name or "bar bending" in text or "bar_mark" in text:
        return "bar_bending_schedule"
    if "reinforcement" in name or "rebar" in text or "stirrup" in text:
        if "schedule" in name or parsed.category_hint == "spreadsheet":
            return "reinforcement_schedule"
        return "reinforcement_drawing"
    if "footing" in name or "foundation" in name or "isolated footing" in text:
        return "foundation_drawing"
    if "beam" in name or "column" in name:
        return "beam_column_detail"
    if "arch" in name or "architectural" in text:
        return "architectural_drawing"
    if "struct" in name or "structural" in text:
        return "structural_drawing"
    if "spec" in name or "specification" in text or parsed.category_hint == "specification":
        return "specification"
    if parsed.category_hint != "unclassified":
        return parsed.category_hint
    return "other"
