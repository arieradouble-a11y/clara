"""Clara — turn complex text into verified plain language.

Public API:
    from clara import simplify_text
    result = simplify_text("Long legal paragraph...", level="plain")
    print(result.simplified)
    print(result.faithfulness.ok)
"""
from .easyread import EasyReadResult, easy_read
from .export import document_html, document_pdf
from .facts import inventory
from .guardrail import Finding, GuardedSimplifyResult, GuardResult, guard, guarded_simplify
from .ingest import IngestResult, from_url, ingest_file
from .pii import (
    PrivateSimplifyResult,
    RedactionResult,
    RestoreResult,
    private_simplify,
    redact,
    restore,
)
from .pipeline import SimplifyResult, simplify_text
from .readability import Readability, analyze
from .semantic import SemanticReport, semantic_check
from .verify import FaithfulnessReport, verify

__version__ = "0.1.0"

__all__ = [
    "simplify_text",
    "SimplifyResult",
    "easy_read",
    "EasyReadResult",
    "analyze",
    "Readability",
    "verify",
    "FaithfulnessReport",
    "guard",
    "guarded_simplify",
    "Finding",
    "GuardResult",
    "GuardedSimplifyResult",
    "redact",
    "restore",
    "private_simplify",
    "RedactionResult",
    "RestoreResult",
    "PrivateSimplifyResult",
    "semantic_check",
    "SemanticReport",
    "document_html",
    "document_pdf",
    "ingest_file",
    "from_url",
    "IngestResult",
    "inventory",
    "__version__",
]
