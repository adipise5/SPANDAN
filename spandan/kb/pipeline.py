"""Reproducible build operations for the SPANDAN legal knowledge base.

The functions in this module move sourced material through mechanical build
steps.  They deliberately do not infer law, resolve conflicts, or approve a
row.  Legal content is supplied by researchers and legal reviewers; this
pipeline preserves, validates, indexes, and packages that content.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import tempfile
import unicodedata
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any, Iterable
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree
from zipfile import ZipFile

import httpx
from pypdf import PdfReader
from .io import file_digest, load_jsonl, load_table, write_table
from .schema import REGISTRY


JSONL_FILES = tuple(REGISTRY)

DIRECTORIES = (
    "sources/files",
    "sources/extracted",
    "law",
    "procedure",
    "fir",
    "interpretation",
    "language",
    "corpus",
    "cases/files",
    "tests",
    "reports",
)

SOURCE_ID = re.compile(r"[A-Z0-9][A-Z0-9._-]{2,119}")
MAX_SOURCE_BYTES = 250 * 1024 * 1024


class PipelineError(ValueError):
    """A safe, user-facing build error."""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _inside(root: Path, relative: str | Path) -> Path:
    """Resolve a KB-relative path without permitting traversal or symlinks out."""
    root = root.resolve()
    candidate = (root / relative).resolve()
    if candidate != root and root not in candidate.parents:
        raise PipelineError(f"Path escapes the KB folder: {relative}")
    return candidate


def _atomic_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _atomic_text(path: Path, text: str) -> None:
    _atomic_bytes(path, text.encode("utf-8"))


def _read_jsonl(root: Path, relative: str, *, required: bool = True) -> list[dict[str, Any]]:
    path = _inside(root, relative)
    if not path.is_file():
        if required:
            raise PipelineError(f"Required KB file is missing: {relative}")
        return []
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise PipelineError(f"{relative}:{number}: invalid JSON: {error.msg}") from error
        if not isinstance(row, dict):
            raise PipelineError(f"{relative}:{number}: each JSONL line must be an object")
        rows.append(row)
    return rows


def _write_jsonl(root: Path, relative: str, rows: Iterable[dict[str, Any]]) -> None:
    payload = "".join(_canonical_json(row) + "\n" for row in rows)
    _atomic_text(_inside(root, relative), payload)


def initialize_kb(root: str | Path, kb_version: str = "kb_v1") -> Path:
    """Create an empty, versioned KB workspace without fabricating legal rows."""
    folder = Path(root).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    for relative in DIRECTORIES:
        _inside(folder, relative).mkdir(parents=True, exist_ok=True)
    for relative in JSONL_FILES:
        path = _inside(folder, relative)
        if not path.exists():
            _atomic_text(path, "")
    frequency = _inside(folder, "reports/frequency_analysis.csv")
    if not frequency.exists():
        _atomic_text(frequency, "offence,count,share\n")
    coverage = _inside(folder, "reports/coverage_report.md")
    if not coverage.exists():
        _atomic_text(coverage, "# KB coverage report\n\nNot built yet.\n")
    conflicts = _inside(folder, "reports/conflicts.md")
    if not conflicts.exists():
        _atomic_text(conflicts, "# Unresolved source conflicts\n\nNo conflict report has been built yet.\n")
    readme = _inside(folder, "README.md")
    if not readme.exists():
        _atomic_text(readme, _readme_template(kb_version))
    release = _inside(folder, "RELEASE.json")
    if not release.exists():
        _atomic_text(release, json.dumps({
            "kb_version": kb_version,
            "date": None,
            "status": "draft",
            "sources_used": [],
            "counts": {},
            "checksums": {},
            "known_gaps": ["The KB has been initialized but legal content has not been loaded."],
        }, ensure_ascii=False, indent=2) + "\n")
    return folder


def _readme_template(kb_version: str) -> str:
    return f"""# SPANDAN knowledge base

Version: `{kb_version}` (draft)

This folder is the versioned input to SPANDAN's legal knowledge pipeline. It
contains structured JSON Lines rule tables and a citation-ready retrieval
corpus. Empty files are intentional until sourced rows are added.

## Trust rules

- Every legal rule must cite a registered source and exact locator.
- Statutory text is copied exactly; explanations are separately authored.
- Historical cases are examples only and must be de-identified before import.
- Conflicting sources remain separate and are marked `conflict`.
- Build tooling never marks content `approved`; only a legal expert may do so.
- Stable IDs are never reused. Superseded rows are deprecated, not deleted.

Run `python -m spandan.kb validate .` before packaging a release.
"""


def add_source(
    root: str | Path,
    *,
    source_id: str,
    title: str,
    publisher: str,
    authority_tier: int,
    licence: str,
    url: str,
    accessed: str | None = None,
    file: str | Path | None = None,
) -> dict[str, Any]:
    """Register one source and preserve its original bytes and checksum."""
    folder = Path(root).resolve()
    if not SOURCE_ID.fullmatch(source_id):
        raise PipelineError("source_id must be a stable 3-120 character uppercase filename-safe identifier")
    if not 1 <= authority_tier <= 5:
        raise PipelineError("authority_tier must be from 1 to 5")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise PipelineError("Every registered source requires its official absolute HTTPS URL")
    existing = _read_jsonl(folder, "sources/sources.jsonl")
    if any(row.get("source_id") == source_id for row in existing):
        raise PipelineError(f"Source id already exists: {source_id}")

    source_name: str
    if file is not None:
        original = Path(file).resolve()
        if not original.is_file():
            raise PipelineError(f"Source file not found: {original}")
        if original.stat().st_size > MAX_SOURCE_BYTES:
            raise PipelineError("Source file exceeds the 250 MB safety limit")
        payload = original.read_bytes()
        suffix = original.suffix.lower() or ".bin"
        source_name = source_id + suffix
    else:
        suffix = Path(unquote(parsed.path)).suffix.lower()
        suffix = suffix if re.fullmatch(r"\.[a-z0-9]{1,10}", suffix) else ".bin"
        source_name = source_id + suffix
        payload = _download_source(url)

    relative = f"sources/files/{source_name}"
    destination = _inside(folder, relative)
    if destination.exists():
        raise PipelineError(f"Destination already exists: {relative}")
    _atomic_bytes(destination, payload)
    row = {
        "source_id": source_id,
        "title": title.strip(),
        "publisher": publisher.strip(),
        "url": url,
        "authority_tier": authority_tier,
        "accessed": accessed or date.today().isoformat(),
        "file": relative,
        "sha256": _sha256(payload),
        "licence": licence.strip(),
    }
    try:
        _validate_registered_row("sources/sources.jsonl", row)
        _write_jsonl(folder, "sources/sources.jsonl", [*existing, row])
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return row


def _download_source(url: str) -> bytes:
    chunks: list[bytes] = []
    size = 0
    try:
        with httpx.Client(follow_redirects=True, trust_env=False, timeout=httpx.Timeout(90, connect=10)) as client:
            with client.stream("GET", url) as response:
                response.raise_for_status()
                length = response.headers.get("content-length")
                if length and length.isdecimal() and int(length) > MAX_SOURCE_BYTES:
                    raise PipelineError("Source download exceeds the 250 MB safety limit")
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_SOURCE_BYTES:
                        raise PipelineError("Source download exceeds the 250 MB safety limit")
                    chunks.append(chunk)
    except httpx.HTTPError as error:
        raise PipelineError(f"Source download failed: {type(error).__name__}") from error
    return b"".join(chunks)


def _validate_registered_row(relative: str, row: dict[str, Any]) -> None:
    REGISTRY[relative].model_validate(row)


def import_rows(root: str | Path, table: str, path: str | Path) -> int:
    """Append sourced draft rule rows, preserving previously reviewed content."""
    model = REGISTRY.get(table)
    if model is None or "status" not in model.model_fields or table == "law/provisions.jsonl":
        raise PipelineError("Choose a rule table other than provisions. Use import-statute for provisions.")
    source_ids = {row.source_id for row in load_table(root, "sources/sources.jsonl")}
    existing = load_table(root, table)
    indexed = {(row.id, row.version): row for row in existing}
    added = []
    for row in load_jsonl(path, model):
        if row.status != "draft":
            raise PipelineError(f"{row.id}: this command imports draft rows only.")
        if any(citation.source_id not in source_ids for citation in row.sources):
            raise PipelineError(f"{row.id}: source is not registered.")
        key = (row.id, row.version)
        if key in indexed:
            if indexed[key] != row:
                raise PipelineError(f"{row.id} version {row.version} already exists with different data.")
            continue
        indexed[key] = row
        added.append(row)
    if added:
        write_table(root, table, [*existing, *added])
    return len(added)


def extract_sources(root: str | Path, source_ids: Iterable[str] | None = None) -> dict[str, str]:
    """Extract registered source text with stable page markers for verification."""
    folder = Path(root).resolve()
    selected = set(source_ids or ())
    rows = _read_jsonl(folder, "sources/sources.jsonl")
    if selected:
        missing = selected - {str(row.get("source_id")) for row in rows}
        if missing:
            raise PipelineError("Unknown source ids: " + ", ".join(sorted(missing)))
    result: dict[str, str] = {}
    for row in rows:
        source_id = str(row["source_id"])
        if selected and source_id not in selected:
            continue
        source_file = _inside(folder, str(row["file"]))
        if not source_file.is_file():
            raise PipelineError(f"Registered source file is missing: {row['file']}")
        if row.get("sha256") and _file_sha256(source_file) != row["sha256"]:
            raise PipelineError(f"Registered checksum does not match source file: {source_id}")
        text = _extract_document(source_file)
        if not re.search(r"\w", re.sub(r"(?m)^--- PAGE \d+ ---$", "", text)):
            raise PipelineError(f"No extractable text found in source: {source_id}")
        relative = f"sources/extracted/{source_id}.txt"
        _atomic_text(_inside(folder, relative), unicodedata.normalize("NFC", text).rstrip() + "\n")
        result[source_id] = relative
    return result


def _extract_document(path: Path) -> str:
    suffix = path.suffix.casefold()
    if suffix == ".pdf":
        try:
            reader = PdfReader(path)
        except Exception as error:
            raise PipelineError(f"Unreadable PDF source: {path.name}") from error
        if reader.is_encrypted:
            raise PipelineError(f"Encrypted PDF source is unsupported: {path.name}")
        pages = []
        for number, page in enumerate(reader.pages, 1):
            pages.append(f"--- PAGE {number} ---\n{page.extract_text() or ''}")
        return "\n\n".join(pages)
    if suffix in {".txt", ".md", ".html", ".htm", ".csv", ".json", ".jsonl"}:
        try:
            return path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as error:
            raise PipelineError(f"Source is not UTF-8 text: {path.name}") from error
    if suffix == ".docx":
        return _extract_docx_source(path)
    raise PipelineError(f"Unsupported source format for text extraction: {path.suffix or '(none)'}")


def _extract_docx_source(path: Path) -> str:
    """Extract full statute DOCX body text without complaint-size limits."""
    word = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with ZipFile(path) as archive:
            entry = archive.getinfo("word/document.xml")
            if entry.file_size > 50 * 1024 * 1024:
                raise PipelineError(f"DOCX XML exceeds the 50 MB extraction limit: {path.name}")
            xml = archive.read(entry)
    except PipelineError:
        raise
    except Exception as error:
        raise PipelineError(f"Unreadable DOCX source: {path.name}") from error
    if b"\0" in xml or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", xml, re.I):
        raise PipelineError(f"Unsupported declarations in DOCX source: {path.name}")
    try:
        body = ElementTree.fromstring(xml).find(f"{word}body")
    except ElementTree.ParseError as error:
        raise PipelineError(f"Unreadable DOCX XML: {path.name}") from error
    if body is None:
        raise PipelineError(f"DOCX has no document body: {path.name}")
    paragraphs = []
    for paragraph in body.iter(f"{word}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{word}t":
                parts.append(node.text or "")
            elif node.tag in (f"{word}br", f"{word}cr"):
                parts.append("\n")
            elif node.tag == f"{word}tab":
                parts.append("\t")
        paragraphs.append("".join(parts))
    return "\n\n".join(paragraphs)


def generate_chunks(root: str | Path) -> list[dict[str, Any]]:
    """Build provision chunks and preserve separately authored corpus entries."""
    folder = Path(root).resolve()
    provisions = [row.model_dump(mode="json") for row in load_table(folder, "law/provisions.jsonl")]
    current = _read_jsonl(folder, "corpus/chunks.jsonl")
    preserved = [row for row in current if row.get("kind") != "statute"]
    generated: list[dict[str, Any]] = []
    for provision in provisions:
        citations = provision.get("sources") or []
        if not citations:
            raise PipelineError(f"Provision {provision.get('id')} has no citation; no chunk was generated")
        source = citations[0]
        pieces = [str(provision.get("text") or "").strip()]
        for field in ("provisos", "explanations", "illustrations"):
            pieces.extend(provision[field])
        text = "\n\n".join(piece for piece in pieces if piece)
        if not text:
            raise PipelineError(f"Provision {provision.get('id')} has no statutory text")
        row = {
            "chunk_id": "CH:" + provision["id"] + (f":v{provision['version']}" if provision["version"] > 1 else ""),
            "text": text,
            "source_id": source["source_id"],
            "locator": source["locator"],
            "act": provision["act"],
            "provisions": [provision["id"]],
            "kind": "statute",
            "authority_tier": provision["authority_tier"],
            "effective_from": provision.get("effective_from"),
            "effective_to": provision.get("effective_to"),
            "language": provision.get("language", "en"),
        }
        _validate_registered_row("corpus/chunks.jsonl", row)
        generated.append(row)
    rows = [*preserved, *generated]
    rows.sort(key=lambda row: str(row.get("chunk_id", "")))
    _write_jsonl(folder, "corpus/chunks.jsonl", rows)
    return generated


_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)),
    ("DOB", re.compile(r"(?i)\b(?:date\s+of\s+birth|dob)\s*[:=-]?\s*\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b")),
    ("ACCOUNT", re.compile(r"(?i)\b(?:account|acct)(?:\s*(?:number|no\.?))?\s*[:#=-]?\s*\d(?:[ -]?\d){5,19}\b")),
    ("VEHICLE", re.compile(r"\b[A-Z]{2}\s*\d{1,2}\s*[A-Z]{1,3}\s*\d{4}\b", re.I)),
    ("PHONE", re.compile(r"(?<![\d+])(?:\+91[ -]?)?[6-9]\d(?:[ -]?\d){8}(?![ -]?\d)")),
    ("ID", re.compile(r"(?<!\d)\d(?:[ -]?\d){11}(?![ -]?\d)")),
    ("ADDRESS", re.compile(r"(?im)^(\s*(?:address|residence|r/o)\s*[:=-]\s*).+$")),
    ("NAME", re.compile(r"(?im)^(\s*(?:name|complainant|victim|accused)\s*[:=-]\s*).+$")),
)


def deidentify_text(text: str) -> tuple[str, dict[str, int]]:
    """Replace recognized identifiers; return counts, never a reversal key."""
    counters: Counter[str] = Counter()

    def token(kind: str) -> str:
        counters[kind] += 1
        return f"⟦{kind}{counters[kind]:03d}⟧"

    output = unicodedata.normalize("NFC", text)
    for kind, pattern in _PII_PATTERNS:
        def replace(match: re.Match[str], kind: str = kind) -> str:
            prefix = match.group(1) if match.lastindex else ""
            return prefix + token(kind)

        output = pattern.sub(replace, output)
    return output, dict(sorted(counters.items()))


def deidentify_file(input_path: str | Path, output_path: str | Path) -> dict[str, int]:
    source, destination = Path(input_path).resolve(), Path(output_path).resolve()
    if source == destination:
        raise PipelineError("De-identification output must not overwrite the source")
    if not source.is_file():
        raise PipelineError(f"Input file not found: {source}")
    if source.suffix.casefold() not in {".txt", ".md", ".csv", ".json", ".jsonl"}:
        raise PipelineError("Automated de-identification writes text formats only")
    try:
        text = source.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise PipelineError("De-identification input must be UTF-8 text") from error
    cleaned, counts = deidentify_text(text)
    _atomic_text(destination, cleaned)
    return counts


def generate_frequency_analysis(root: str | Path) -> list[dict[str, Any]]:
    folder = Path(root).resolve()
    cases = _read_jsonl(folder, "cases/historical_cases.jsonl")
    counts: Counter[str] = Counter()
    for case in cases:
        # Count an offence at most once per case. Old sections are retained for
        # provenance but cannot substitute for a reviewed old-to-new mapping.
        sections = {str(item) for item in case.get("mapped_sections", []) if str(item).strip()}
        counts.update(sections)
    total = sum(counts.values())
    rows = [
        {"offence": offence, "count": count, "share": round(count / total, 8) if total else 0}
        for offence, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    path = _inside(folder, "reports/frequency_analysis.csv")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent, text=True)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=("offence", "count", "share"))
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return rows


def generate_coverage_report(root: str | Path) -> str:
    folder = Path(root).resolve()
    tables = {relative: _read_jsonl(folder, relative) for relative in JSONL_FILES}
    provisions = tables["law/provisions.jsonl"]
    schedule = tables["law/schedule.jsonl"]
    elements = tables["law/elements.jsonl"]
    exceptions = tables["law/exceptions.jsonl"]
    neighbours = tables["law/neighbours.jsonl"]
    missing = tables["fir/missing_info.jsonl"]
    procedures = tables["procedure/procedure_rules.jsonl"]
    evidence = tables["procedure/evidence_requirements.jsonl"]
    tier_a = sorted({row["provision"] for row in elements
                     if row.get("tier") == "A" and row.get("status") != "deprecated"})

    def referenced(rows: list[dict[str, Any]], provision: str, *fields: str) -> bool:
        title = next((str(p.get("title", "")) for p in provisions if p.get("id") == provision), "")
        candidates = {provision, title.casefold(), title.casefold().replace(" ", "_")}
        for row in rows:
            values: list[Any] = []
            for field in fields:
                value = row.get(field)
                values.extend(value if isinstance(value, list) else [value])
            if any(str(value) in candidates or str(value).casefold() in candidates for value in values if value):
                return True
        return False

    lines = [
        "# KB coverage report",
        "",
        "Generated mechanically from the current JSONL tables. It does not constitute legal approval.",
        "",
        "## Table counts",
        "",
        "| File | Rows |",
        "| --- | ---: |",
    ]
    lines.extend(f"| `{relative}` | {len(rows)} |" for relative, rows in tables.items())
    lines.extend(["", "## Tier A checklist coverage", "",
                  "| Provision | Schedule | Elements | Exceptions | Neighbours | Missing information | Procedure | Evidence |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- |"])
    for provision in tier_a:
        element_ids = {row["id"] for row in elements if row["provision"] == provision}
        schedule_row = next((row for row in schedule if row["provision"] == provision), {})
        from .validate import _applies

        flags = (
            referenced(schedule, provision, "provision"),
            referenced(elements, provision, "provision"),
            referenced(exceptions, provision, "applies_to"),
            referenced(neighbours, provision, "from", "to"),
            referenced(missing, provision, "applies_to", "offence_group"),
            any(_applies(row, provision, None, schedule_row.get("max_years")) for row in procedures),
            any(element_ids.intersection(row.get("applies_to_elements", [])) for row in evidence),
        )
        lines.append("| " + " | ".join([f"`{provision}`", *("yes" if flag else "MISSING" for flag in flags)]) + " |")
    if not tier_a:
        lines.append("| _No Tier A provisions declared_ | - | - | - | - | - | - | - |")

    bns = [row for row in provisions if row.get("act") == "BNS"]
    schedule_ids = {row.get("provision") for row in schedule}
    missing_schedule = [str(row["id"]) for row in bns if row.get("kind") == "offence" and row.get("id") not in schedule_ids]
    lines.extend(["", "## Known mechanical gaps", ""])
    lines.append(f"- BNS provisions marked as offences without a schedule row: {len(missing_schedule)}")
    lines.extend(f"  - `{identifier}`" for identifier in missing_schedule)
    lines.append(f"- Tier A provisions declared: {len(tier_a)}")
    lines.append(f"- Golden cases: {len(tables['tests/golden_cases.jsonl'])}")
    output = "\n".join(lines).rstrip() + "\n"
    _atomic_text(_inside(folder, "reports/coverage_report.md"), output)
    return output


def generate_conflicts_report(root: str | Path) -> str:
    folder = Path(root).resolve()
    conflicts: list[tuple[str, dict[str, Any]]] = []
    for relative in JSONL_FILES:
        for row in _read_jsonl(folder, relative):
            if row.get("status") == "conflict":
                conflicts.append((relative, row))
    lines = [
        "# Unresolved source conflicts",
        "",
        "This report lists conflicts without choosing between the cited sources.",
        "",
    ]
    if not conflicts:
        lines.append("No rows are currently marked `conflict`.")
    for relative, row in sorted(conflicts, key=lambda item: (item[0], str(item[1].get("id", "")))):
        identifier = row.get("id") or row.get("source_id") or row.get("chunk_id") or "unidentified row"
        lines.extend([f"## `{identifier}`", "", f"- File: `{relative}`"])
        for citation in row.get("sources") or []:
            lines.append(f"- Source: `{citation.get('source_id', '')}` at `{citation.get('locator', '')}`")
        note = row.get("notes") or row.get("note") or row.get("reason")
        if note:
            lines.append(f"- Note: {note}")
        lines.append("")
    output = "\n".join(lines).rstrip() + "\n"
    _atomic_text(_inside(folder, "reports/conflicts.md"), output)
    return output


def build_release(root: str | Path, kb_version: str | None = None) -> dict[str, Any]:
    """Write reproducible release metadata for the current directory contents."""
    folder = Path(root).resolve()
    current: dict[str, Any] = {}
    release_path = _inside(folder, "RELEASE.json")
    if release_path.is_file():
        try:
            current = json.loads(release_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, TypeError):
            current = {}
    version = kb_version or current.get("kb_version") or "kb_v1"
    sources = _read_jsonl(folder, "sources/sources.jsonl")
    counts = {relative: len(_read_jsonl(folder, relative)) for relative in JSONL_FILES}
    checksums: dict[str, str] = {}
    for path in _release_files(folder):
        relative = path.relative_to(folder).as_posix()
        if relative == "RELEASE.json":
            continue
        checksums[relative] = file_digest(path)
    release = {
        "kb_version": version,
        "date": date.today().isoformat(),
        "status": "draft",
        "sources_used": sorted(str(row["source_id"]) for row in sources),
        "counts": counts,
        "checksums": dict(sorted(checksums.items())),
        "known_gaps": sorted(set(
            [gap for gap in current.get("known_gaps", [])
             if gap != "The KB has been initialized but legal content has not been loaded."
             and not (gap.startswith("No rows in ") and gap.removeprefix("No rows in ").removesuffix(".") in counts)]
            + [f"No rows in {table}." for table, count in counts.items() if count == 0]
        )),
    }
    _atomic_text(release_path, json.dumps(release, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return release


def _release_files(root: Path) -> list[Path]:
    files = []
    for path in root.rglob("*"):
        if path == root / "RELEASE.sig":
            continue
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(root)
        if any(part.startswith(".") for part in relative.parts):
            continue
        if path.suffix.casefold() in {".zip", ".part", ".tmp"}:
            continue
        files.append(path)
    return sorted(files, key=lambda path: path.relative_to(root).as_posix())


def build_kb(root: str | Path, kb_version: str | None = None):
    """Run deterministic derived-data and release-validation steps."""
    folder = Path(root).resolve()
    generate_chunks(folder)
    generate_frequency_analysis(folder)
    generate_coverage_report(folder)
    generate_conflicts_report(folder)
    build_release(folder, kb_version)
    from .validate import validate_kb

    return validate_kb(folder)


def package_kb(
    root: str | Path,
    output: str | Path | None = None,
    *,
    allow_incomplete: bool = False,
) -> Path:
    """Create a deterministic ZIP after validation (unless explicitly drafting)."""
    folder = Path(root).resolve()
    from .validate import validate_kb

    report = validate_kb(folder)
    if any(finding.code.startswith("privacy.") for finding in report.findings):
        raise PipelineError("Historical case privacy checks must pass before packaging")
    if not allow_incomplete and not report.ok:
        raise PipelineError("KB validation failed; use --allow-incomplete only for a draft review package")
    release_path = _inside(folder, "RELEASE.json")
    if not release_path.is_file():
        raise PipelineError("RELEASE.json is missing; run the build command first")
    try:
        release = json.loads(release_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise PipelineError("RELEASE.json is invalid") from error
    version = re.sub(r"[^A-Za-z0-9._-]", "-", str(release.get("kb_version") or "draft"))
    destination = Path(output).resolve() if output else folder.with_name(f"{folder.name}-{version}.zip")
    if destination == folder or folder in destination.parents:
        raise PipelineError("Package output must be outside the KB folder")
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{destination.name}.", suffix=".part", dir=destination.parent)
    os.close(handle)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            files = _release_files(folder)
            signature = folder / "RELEASE.sig"
            if signature.is_file() and not signature.is_symlink():
                files.append(signature)
            for path in sorted(files):
                relative = PurePosixPath(folder.name) / path.relative_to(folder).as_posix()
                info = zipfile.ZipInfo(str(relative), date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        os.replace(temporary, destination)
    except Exception:
        Path(temporary).unlink(missing_ok=True)
        raise
    return destination


def _report_ok(report: Any) -> bool:
    for attribute in ("ok", "valid", "passed"):
        value = getattr(report, attribute, None)
        if isinstance(value, bool):
            return value
    if isinstance(report, dict):
        if isinstance(report.get("ok"), bool):
            return report["ok"]
        findings = report.get("findings", [])
    else:
        findings = getattr(report, "findings", [])
    return not any(
        (finding.get("severity") if isinstance(finding, dict) else getattr(finding, "severity", "")) == "error"
        for finding in findings
    )

