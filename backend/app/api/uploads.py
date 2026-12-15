"""Validated local evidence file storage helper for Milestone 7 bill uploads."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePath
import re
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
DEFAULT_UPLOAD_DIR = REPO_ROOT / "data" / "uploads"

ALLOWED_EVIDENCE_EXTENSIONS: frozenset[str] = frozenset(
    {".txt", ".pdf", ".png", ".jpg", ".jpeg", ".webp"}
)
MAX_UPLOAD_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB

_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9._-]+")


class EvidenceUploadError(ValueError):
    """Raised when an uploaded bill document fails validation."""


@dataclass(frozen=True)
class StoredEvidenceFile:
    """Metadata describing a validated, persisted bill evidence file."""

    claim_id: uuid.UUID
    original_filename: str
    stored_filename: str
    relative_path: str
    absolute_path: Path
    content_type: str
    size_bytes: int
    extension: str


def _validate_file_signature(extension: str, raw_bytes: bytes) -> None:
    """Perform lightweight content-type / magic-byte validation matching the extension."""
    if not raw_bytes:
        raise EvidenceUploadError("Uploaded file is empty.")
    if len(raw_bytes) > MAX_UPLOAD_SIZE_BYTES:
        raise EvidenceUploadError(
            f"Uploaded file exceeds maximum allowed size of {MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)} MB."
        )

    if extension == ".pdf":
        if not raw_bytes.lstrip().startswith(b"%PDF-"):
            raise EvidenceUploadError("Invalid PDF file: missing %PDF- header.")
    elif extension == ".txt":
        if b"\x00" in raw_bytes:
            raise EvidenceUploadError("Invalid TXT file: binary NUL bytes detected.")
        try:
            raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            try:
                raw_bytes.decode("latin-1")
            except UnicodeDecodeError as exc:
                raise EvidenceUploadError("Invalid TXT file: unable to decode text.") from exc
    elif extension == ".png":
        if not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise EvidenceUploadError("Invalid PNG file signature.")
    elif extension in (".jpg", ".jpeg"):
        if not raw_bytes.startswith(b"\xff\xd8\xff"):
            raise EvidenceUploadError("Invalid JPEG file signature.")
    elif extension == ".webp":
        if not (raw_bytes.startswith(b"RIFF") and raw_bytes[8:12] == b"WEBP"):
            raise EvidenceUploadError("Invalid WEBP file signature.")


def sanitize_filename(raw_filename: str | None) -> tuple[str, str]:
    """Validate and sanitize a client-provided filename, returning (safe_name, extension)."""
    if not raw_filename or not raw_filename.strip():
        raise EvidenceUploadError("Filename must not be empty.")

    base = PurePath(raw_filename.replace("\\", "/")).name.strip()
    if not base or base in (".", ".."):
        raise EvidenceUploadError("Invalid filename.")

    ext = Path(base).suffix.lower()
    if ext not in ALLOWED_EVIDENCE_EXTENSIONS:
        allowed_list = ", ".join(sorted(ALLOWED_EVIDENCE_EXTENSIONS))
        raise EvidenceUploadError(
            f"Unsupported file type {ext!r}. Allowed extensions: {allowed_list}."
        )

    stem = _SAFE_STEM_RE.sub("_", Path(base).stem).strip("._") or "evidence"
    safe_original = f"{stem[:80]}{ext}"
    return safe_original, ext


def save_claim_evidence_file(
    *,
    claim_id: uuid.UUID,
    filename: str | None,
    content_type: str | None,
    raw_bytes: bytes,
    upload_dir: Path = DEFAULT_UPLOAD_DIR,
) -> StoredEvidenceFile:
    """Validate and store an uploaded bill document under a safe generated filename."""
    safe_original, ext = sanitize_filename(filename)
    _validate_file_signature(ext, raw_bytes)

    claim_dir = upload_dir / str(claim_id)
    claim_dir.mkdir(parents=True, exist_ok=True)

    stored_filename = f"{uuid.uuid4().hex[:16]}_{safe_original}"
    target_path = (claim_dir / stored_filename).resolve()
    if claim_dir.resolve() not in target_path.parents:
        raise EvidenceUploadError("Resolved storage path escapes upload directory.")

    target_path.write_bytes(raw_bytes)
    rel_path = f"{claim_id}/{stored_filename}"

    return StoredEvidenceFile(
        claim_id=claim_id,
        original_filename=safe_original,
        stored_filename=stored_filename,
        relative_path=rel_path,
        absolute_path=target_path,
        content_type=(content_type or "application/octet-stream").strip(),
        size_bytes=len(raw_bytes),
        extension=ext,
    )
