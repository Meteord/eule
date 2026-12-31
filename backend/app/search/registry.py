"""Embedding space registry (ADR 0009, ADR 0010).

``EULE_EMBEDDING_SPACES`` declares named vector spaces. Each space has a
validated identifier-safe name, provider, model/version, dimension count and
modality list. Space names become the ``emb_<space>`` node property and part
of the ``vec_<label>_<space>`` index name, so they must be valid Cypher
identifier fragments. Models are never hardcoded here or anywhere else in the
code base; the registry only describes what configuration declared.

Coverage rules:

- A text-only space (``modalities`` contains ``text`` and not ``image``) covers
  the text representations of ``Paper``, ``Chunk``, ``Note`` and ``Figure``.
- An image-capable space (``modalities`` contains ``image``) is the multimodal
  figure space from ADR 0010. It covers the ``Figure`` crop image; text
  queries are embedded into the same space because ``text`` is also one of
  its modalities.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

Modality = Literal["text", "image"]
EmbeddingTask = Literal["document", "query"]

MODALITIES: tuple[Modality, ...] = ("text", "image")
EMBEDDING_TASKS: tuple[EmbeddingTask, ...] = ("document", "query")

MAX_VECTOR_DIMENSIONS = 4096
MAX_SPACE_NAME_LENGTH = 32

_SPACE_NAME_PATTERN = re.compile(r"\A[a-z][a-z0-9_]*\Z")
_PROVIDER_NAME_PATTERN = re.compile(r"\A[a-z][a-z0-9_-]*\Z")
_MODEL_VERSION_PATTERN = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/@+-]*\Z")
_SPACE_FIELDS = frozenset({"provider", "model", "version", "dims", "modalities"})

TEXT_COVERED_LABELS: tuple[str, ...] = ("Paper", "Chunk", "Note", "Figure")
IMAGE_COVERED_LABELS: tuple[str, ...] = ("Figure",)
VECTOR_LABELS: tuple[str, ...] = ("Paper", "Chunk", "Note", "Figure")
DEFAULT_SPACE_VERSION = "1"


class EmbeddingRegistryError(ValueError):
    """Raised when the embedding space configuration is malformed."""


@dataclass(frozen=True, slots=True)
class EmbeddingSpaceSpec:
    """One validated embedding space declared in configuration."""

    name: str
    provider: str
    model: str
    version: str
    dims: int
    modalities: tuple[Modality, ...]

    @property
    def meta(self) -> str:
        """Producing-model metadata recorded on nodes for this space."""

        return f"{self.provider}/{self.model}@{self.version}"

    @property
    def property_name(self) -> str:
        """Neo4j node property storing vectors for this space (``emb_<space>``)."""

        return f"emb_{self.name}"

    @property
    def accepts_text(self) -> bool:
        return "text" in self.modalities

    @property
    def accepts_image(self) -> bool:
        return "image" in self.modalities

    @property
    def is_image_space(self) -> bool:
        """Image-capable spaces cover figure crop images (ADR 0010)."""

        return "image" in self.modalities

    @property
    def is_text_space(self) -> bool:
        return "text" in self.modalities and "image" not in self.modalities

    @property
    def covered_labels(self) -> tuple[str, ...]:
        return IMAGE_COVERED_LABELS if self.is_image_space else TEXT_COVERED_LABELS


@dataclass(frozen=True, slots=True)
class EmbeddingSpaceRegistry:
    """Immutable lookup of configured embedding spaces."""

    spaces: tuple[EmbeddingSpaceSpec, ...] = ()

    def __iter__(self) -> Iterator[EmbeddingSpaceSpec]:
        return iter(self.spaces)

    def __len__(self) -> int:
        return len(self.spaces)

    def __bool__(self) -> bool:
        return bool(self.spaces)

    def __contains__(self, name: object) -> bool:
        return any(spec.name == name for spec in self.spaces)

    def get(self, name: str) -> EmbeddingSpaceSpec:
        for spec in self.spaces:
            if spec.name == name:
                return spec
        raise KeyError(name)

    def require(self, name: str) -> EmbeddingSpaceSpec:
        try:
            return self.get(name)
        except KeyError as exc:
            known = ", ".join(spec.name for spec in self.spaces) or "(none)"
            raise EmbeddingRegistryError(
                f"Unknown embedding space {name!r}; configured spaces: {known}"
            ) from exc

    def names(self) -> tuple[str, ...]:
        return tuple(spec.name for spec in self.spaces)

    def text_spaces(self) -> tuple[EmbeddingSpaceSpec, ...]:
        return tuple(spec for spec in self.spaces if spec.is_text_space)

    def image_spaces(self) -> tuple[EmbeddingSpaceSpec, ...]:
        return tuple(spec for spec in self.spaces if spec.is_image_space)

    def for_label(self, label: str) -> tuple[EmbeddingSpaceSpec, ...]:
        if label not in VECTOR_LABELS:
            raise EmbeddingRegistryError(f"Unknown vector label: {label!r}")
        return tuple(spec for spec in self.spaces if label in spec.covered_labels)

    def vector_property(self, space_name: str) -> str:
        return self.require(space_name).property_name


def vector_index_name(label: str, space_name: str) -> str:
    """Return the vector index name ``vec_<label>_<space>``.

    Labels use the same lowercase style as the existing constraints and
    full-text indexes (``ft_chunk`` -> ``vec_chunk_text``).
    """

    if label not in VECTOR_LABELS:
        raise EmbeddingRegistryError(f"Unknown vector label: {label!r}")
    if _SPACE_NAME_PATTERN.fullmatch(space_name) is None:
        raise EmbeddingRegistryError(f"Invalid embedding space name: {space_name!r}")
    return f"vec_{label.lower()}_{space_name}"


def _pairs_to_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise EmbeddingRegistryError(f"Duplicate embedding space entry: {key!r}")
        result[key] = value
    return result


def _validate_space_name(name: Any) -> str:
    if not isinstance(name, str):
        raise EmbeddingRegistryError("Embedding space names must be strings")
    if len(name) > MAX_SPACE_NAME_LENGTH or _SPACE_NAME_PATTERN.fullmatch(name) is None:
        raise EmbeddingRegistryError(
            "Embedding space name must be an identifier fragment matching "
            f"[a-z][a-z0-9_]* (at most {MAX_SPACE_NAME_LENGTH} characters): {name!r}"
        )
    return name


def _validate_provider(name: str, provider: Any) -> str:
    if not isinstance(provider, str):
        raise EmbeddingRegistryError(f"Space {name!r}: provider must be a string")
    cleaned = provider.strip()
    if not cleaned or len(cleaned) > MAX_SPACE_NAME_LENGTH:
        raise EmbeddingRegistryError(f"Space {name!r}: provider must not be blank")
    if _PROVIDER_NAME_PATTERN.fullmatch(cleaned) is None:
        raise EmbeddingRegistryError(
            f"Space {name!r}: provider must match [a-z][a-z0-9_-]*: {cleaned!r}"
        )
    return cleaned


def _validate_model_or_version(name: str, field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise EmbeddingRegistryError(f"Space {name!r}: {field_name} must be a string")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 128:
        raise EmbeddingRegistryError(f"Space {name!r}: {field_name} must not be blank")
    if _MODEL_VERSION_PATTERN.fullmatch(cleaned) is None:
        raise EmbeddingRegistryError(
            f"Space {name!r}: {field_name} must not contain whitespace or control "
            f"characters: {cleaned!r}"
        )
    return cleaned


def _validate_dims(name: str, dims: Any) -> int:
    if isinstance(dims, bool) or not isinstance(dims, int):
        raise EmbeddingRegistryError(f"Space {name!r}: dims must be a positive integer")
    if not 1 <= dims <= MAX_VECTOR_DIMENSIONS:
        raise EmbeddingRegistryError(
            f"Space {name!r}: dims must be between 1 and {MAX_VECTOR_DIMENSIONS}: {dims}"
        )
    return dims


def _validate_modalities(name: str, raw: Any) -> tuple[Modality, ...]:
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise EmbeddingRegistryError(
            f"Space {name!r}: modalities must be a non-empty list of 'text' and/or 'image'"
        )
    if not raw:
        raise EmbeddingRegistryError(f"Space {name!r}: modalities must not be empty")
    selected: set[Modality] = set()
    for item in raw:
        if not isinstance(item, str) or item not in MODALITIES:
            raise EmbeddingRegistryError(
                f"Space {name!r}: unknown modality {item!r}; allowed: {', '.join(MODALITIES)}"
            )
        modality = cast(Modality, item)
        if modality in selected:
            raise EmbeddingRegistryError(f"Space {name!r}: duplicate modality {modality!r}")
        selected.add(modality)
    return tuple(modality for modality in MODALITIES if modality in selected)


def parse_space_spec(name: Any, raw: Any) -> EmbeddingSpaceSpec:
    """Validate one space entry and return its normalized specification."""

    validated_name = _validate_space_name(name)
    if not isinstance(raw, Mapping):
        raise EmbeddingRegistryError(f"Space {validated_name!r}: entry must be a JSON object")
    unknown = sorted(str(key) for key in raw if key not in _SPACE_FIELDS)
    if unknown:
        raise EmbeddingRegistryError(
            f"Space {validated_name!r}: unknown fields: {', '.join(unknown)}"
        )
    missing = [field for field in ("provider", "model", "dims", "modalities") if field not in raw]
    if missing:
        raise EmbeddingRegistryError(
            f"Space {validated_name!r}: missing required fields: {', '.join(missing)}"
        )
    version = raw.get("version", DEFAULT_SPACE_VERSION)
    return EmbeddingSpaceSpec(
        name=validated_name,
        provider=_validate_provider(validated_name, raw["provider"]),
        model=_validate_model_or_version(validated_name, "model", raw["model"]),
        version=_validate_model_or_version(validated_name, "version", version),
        dims=_validate_dims(validated_name, raw["dims"]),
        modalities=_validate_modalities(validated_name, raw["modalities"]),
    )


def parse_embedding_spaces(raw: Any) -> EmbeddingSpaceRegistry:
    """Parse and validate the ``EULE_EMBEDDING_SPACES`` configuration value."""

    if raw is None:
        return EmbeddingSpaceRegistry()
    if isinstance(raw, EmbeddingSpaceRegistry):
        return raw
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return EmbeddingSpaceRegistry()
        try:
            decoded = json.loads(raw, object_pairs_hook=_pairs_to_object)
        except EmbeddingRegistryError:
            raise
        except json.JSONDecodeError as exc:
            raise EmbeddingRegistryError(
                f"EULE_EMBEDDING_SPACES must be a JSON object: {exc.msg}"
            ) from exc
        raw = decoded
    if not isinstance(raw, Mapping):
        raise EmbeddingRegistryError("EULE_EMBEDDING_SPACES must be a JSON object")
    specs: list[EmbeddingSpaceSpec] = []
    seen: set[str] = set()
    for name, entry in raw.items():
        spec = parse_space_spec(name, entry)
        if spec.name in seen:
            raise EmbeddingRegistryError(f"Duplicate embedding space entry: {spec.name!r}")
        seen.add(spec.name)
        specs.append(spec)
    specs.sort(key=lambda spec: spec.name)
    return EmbeddingSpaceRegistry(spaces=tuple(specs))


def spaces_to_config(registry: EmbeddingSpaceRegistry) -> dict[str, dict[str, Any]]:
    """Serialize a registry back into a plain mapping (used by settings)."""

    return {
        spec.name: {
            "provider": spec.provider,
            "model": spec.model,
            "version": spec.version,
            "dims": spec.dims,
            "modalities": list(spec.modalities),
        }
        for spec in registry
    }
