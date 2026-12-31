"""Parsed-document structure mapping and structure-aware chunking."""

from app.ingest.structure.chunking import (
    DEFAULT_CHUNKING_CONFIG,
    ChunkingConfig,
    chunk_section_text,
    normalize_section_text,
    reconstruct_section_text,
)
from app.ingest.structure.citations import (
    ReferenceCitationResolver,
    build_reference_stub,
    extract_reference_identifiers,
)
from app.ingest.structure.mapping import (
    CitationResolver,
    PaperStructureWriter,
    build_paper_structure,
    chunking_config_from_settings,
    map_parsed_document,
    write_parsed_document_structure,
)

__all__ = [
    "DEFAULT_CHUNKING_CONFIG",
    "ChunkingConfig",
    "CitationResolver",
    "PaperStructureWriter",
    "ReferenceCitationResolver",
    "build_paper_structure",
    "chunk_section_text",
    "build_reference_stub",
    "chunking_config_from_settings",
    "extract_reference_identifiers",
    "map_parsed_document",
    "normalize_section_text",
    "reconstruct_section_text",
    "write_parsed_document_structure",
]
