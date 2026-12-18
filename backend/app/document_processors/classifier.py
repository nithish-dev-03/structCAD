import base64
import json
import logging
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.document_processors.base import ParsedDocumentResult

logger = logging.getLogger(__name__)

ClassificationCategory = Literal[
    "architectural_drawing",
    "structural_drawing",
    "reinforcement_drawing",
    "foundation_drawing",
    "beam_column_detail",
    "bar_bending_schedule",
    "reinforcement_schedule",
    "spreadsheet",
    "specification",
    "reference_cad",
    "other",
]


class AIDocumentClassification(BaseModel):
    """Structured Gemini classification output for uploaded engineering files."""

    category: ClassificationCategory
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    reason: str = Field(default="", max_length=300)

ALLOWED_EXTENSIONS = {
    ".pdf",
    ".dwg",
    ".dxf",
    ".sdi",
    ".xlsx",
    ".xls",
    ".csv",
    ".json",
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
    if ext == ".json":
        try:
            json.loads(file_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            return False, f"File extension is .json, but content is not valid UTF-8 JSON: {exc}"

    return True, None


def is_non_design_reference_doc(
    filename: str,
    extracted_text: str | None = None,
    category_hint: str | None = None,
) -> bool:
    """Identify test matrices, data dictionaries, QA reports, and runbooks that are NOT design inputs."""
    if category_hint == "non_design_reference":
        return True
    name = filename.lower()
    if any(
        token in name
        for token in (
            "test_case_matrix",
            "data_dictionary",
            "testing_instructions",
            "upload_and_testing",
            "operator_runbook",
            "source_inventory",
            "conflict_report",
            "missing_data_report",
            "correction_log",
            "extraction_report",
            "validation_report",
            "dxf_audit_manifest",
            "data_consistency_report",
            "qa_execution_report",
            "expected_extraction_results",
            "expected_generation_results",
            "expected_member_classification",
            "expected_validation_results",
            "final_dataset_audit_report",
        )
    ):
        return True
    low_text = (extracted_text or "")[:1200].lower()
    return any(
        phrase in low_text
        for phrase in (
            "expected_gate_state",
            "expected_finding",
            "engineering data dictionary",
            "operator runbook for structcad",
            "dynamic_audit_not_hardcoded",
        )
    )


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


class DocumentClassifier(ABC):
    """Interface for classifying an uploaded engineering document into a known category."""

    @abstractmethod
    def classify(
        self,
        file_path: Path | None,
        filename: str,
        parsed: ParsedDocumentResult,
    ) -> tuple[str, dict[str, Any]]:
        """Return (category, classification_metadata)."""
        ...


class HeuristicDocumentClassifier(DocumentClassifier):
    """Deterministic keyword/parser heuristic classifier (no external API calls)."""

    def __init__(self, *, source_label: str = "deterministic_heuristic") -> None:
        self.source_label = source_label

    def classify(
        self,
        file_path: Path | None,
        filename: str,
        parsed: ParsedDocumentResult,
    ) -> tuple[str, dict[str, Any]]:
        category = classify_document(filename, parsed)
        return category, {
            "classification_source": self.source_label,
            "classification_confidence": 0.7 if category != "other" else 0.4,
            "classification_reason": "Classified deterministically from filename, format, and extracted text.",
        }


class GeminiDocumentClassifier(DocumentClassifier):
    """AI-powered document classifier using Google Gemini with deterministic fallback."""

    _IMAGE_MIME_MAP = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }

    def __init__(self, fallback: DocumentClassifier | None = None) -> None:
        self.fallback = fallback or HeuristicDocumentClassifier(
            source_label="deterministic_fallback"
        )

    def _is_ai_available(self) -> bool:
        from app.core.config import get_settings

        cfg = get_settings()
        return bool(cfg.GOOGLE_API_KEY and cfg.GOOGLE_MODEL)

    def classify(
        self,
        file_path: Path | None,
        filename: str,
        parsed: ParsedDocumentResult,
    ) -> tuple[str, dict[str, Any]]:
        # Unambiguous CADS RC BBS format is already deterministic
        if parsed.parser_used == "cads_rc_sdi":
            return "bar_bending_schedule", {
                "classification_source": "deterministic_parser",
                "classification_confidence": 1.0,
                "classification_reason": "Native CADS RC .SDI bar bending schedule file.",
            }

        if not self._is_ai_available():
            return self.fallback.classify(file_path, filename, parsed)

        try:
            from langchain_core.messages import HumanMessage

            from app.integrations.google_genai.client import get_gemini_chat_model

            model = get_gemini_chat_model()
            structured_model = model.with_structured_output(AIDocumentClassification)

            text_sample = (parsed.extracted_text or "").strip()[:3500]
            meta_summary = json.dumps(parsed.metadata or {}, default=str)[:800]
            prompt = (
                "Classify this uploaded construction/engineering file into the single best "
                "document category.\n"
                "Category definitions:\n"
                "- architectural_drawing: Building floor plans, architectural layouts, room/space "
                "dimensions, site plans, architectural elevations/sections.\n"
                "- structural_drawing: Structural framing/GA plans, structural layout drawings, "
                "structural member schedules & notes without detailed rebar bending schedules.\n"
                "- reinforcement_drawing: Drawings showing rebar placement, bar callouts, "
                "stirrup zones, or detailing diagrams.\n"
                "- foundation_drawing: Footing, pile cap, raft, or foundation layout/detail drawings.\n"
                "- beam_column_detail: Beam or column structural/rebar detail sheets.\n"
                "- bar_bending_schedule: Bar bending schedules (BBS) with bar marks, shape codes, "
                "cut lengths, or bending dimensions.\n"
                "- reinforcement_schedule: Tabular bar diameter/spacing/quantity schedules "
                "without bending shape codes.\n"
                "- spreadsheet: General tabular engineering spreadsheet that is not a BBS or rebar schedule.\n"
                "- specification: Design specifications, general notes, project briefs/scope, "
                "concrete grade/cover rules, engineering standards.\n"
                "- reference_cad: Reference CAD template/drafting convention drawing (e.g. before-detailing CAD).\n"
                "- other: Unclear or unrelated document.\n\n"
                f"Filename: {filename}\n"
                f"Parser used: {parsed.parser_used}\n"
                f"Metadata: {meta_summary}\n"
                f"Extracted content snippet:\n{text_sample or '[No text extracted]'}"
            )

            ext = Path(filename).suffix.lower()
            content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            if (
                file_path is not None
                and ext in self._IMAGE_MIME_MAP
                and file_path.exists()
                and file_path.stat().st_size <= 8 * 1024 * 1024
            ):
                b64 = base64.b64encode(file_path.read_bytes()).decode("ascii")
                content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{self._IMAGE_MIME_MAP[ext]};base64,{b64}"},
                    }
                )

            result = structured_model.invoke([HumanMessage(content=content)])
            return result.category, {
                "classification_source": "ai_gemini",
                "classification_confidence": round(float(result.confidence), 3),
                "classification_reason": result.reason,
            }
        except Exception as exc:
            logger.warning("Gemini document classification failed for %s: %s", filename, exc)
            return self.fallback.classify(file_path, filename, parsed)
