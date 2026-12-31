import json
import os
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.search.registry import (
    EmbeddingRegistryError,
    EmbeddingSpaceRegistry,
    parse_embedding_spaces,
    parse_space_spec,
    spaces_to_config,
    vector_index_name,
)

TEXT_SPACE: dict[str, Any] = {
    "provider": "fake",
    "model": "fake-text-v1",
    "version": "1",
    "dims": 4,
    "modalities": ["text"],
}
IMAGE_SPACE: dict[str, Any] = {
    "provider": "fake",
    "model": "fake-mm-v2",
    "version": "2",
    "dims": 4,
    "modalities": ["text", "image"],
}


def _registry_json(**spaces: object) -> str:
    return json.dumps(spaces)


def test_empty_registry_forms() -> None:
    for raw in (None, "", "   ", "{}", {}):
        registry = parse_embedding_spaces(raw)
        assert len(registry) == 0
        assert not registry
        assert registry.names() == ()
        assert registry.text_spaces() == ()
        assert registry.image_spaces() == ()


def test_parse_text_and_image_spaces() -> None:
    registry = parse_embedding_spaces(_registry_json(image=IMAGE_SPACE, text=TEXT_SPACE))

    assert registry.names() == ("image", "text")
    text = registry.require("text")
    assert text.provider == "fake"
    assert text.model == "fake-text-v1"
    assert text.version == "1"
    assert text.dims == 4
    assert text.modalities == ("text",)
    assert text.meta == "fake/fake-text-v1@1"
    assert text.property_name == "emb_text"
    assert text.is_text_space
    assert not text.is_image_space
    assert text.covered_labels == ("Paper", "Chunk", "Note", "Figure")

    image = registry.require("image")
    assert image.meta == "fake/fake-mm-v2@2"
    assert image.property_name == "emb_image"
    assert image.is_image_space
    assert not image.is_text_space
    assert image.accepts_text
    assert image.accepts_image
    assert image.covered_labels == ("Figure",)

    assert registry.text_spaces() == (text,)
    assert registry.image_spaces() == (image,)
    assert registry.for_label("Chunk") == (text,)
    assert registry.for_label("Figure") == (image, text)
    assert "text" in registry
    assert "missing" not in registry
    assert registry.vector_property("text") == "emb_text"


def test_parse_mapping_and_normalization() -> None:
    registry = parse_embedding_spaces(
        {
            "text": {
                "provider": " fake ",
                "model": " model/name:1 ",
                "dims": 4,
                "modalities": ["text"],
            }
        }
    )

    spec = registry.require("text")
    assert spec.provider == "fake"
    assert spec.model == "model/name:1"
    assert spec.version == "1"
    assert spaces_to_config(registry) == {
        "text": {
            "provider": "fake",
            "model": "model/name:1",
            "version": "1",
            "dims": 4,
            "modalities": ["text"],
        }
    }
    assert parse_embedding_spaces(registry) is registry


def test_modalities_are_canonicalized_and_order_does_not_matter() -> None:
    spec = parse_space_spec(
        "mm",
        {
            "provider": "fake",
            "model": "m",
            "dims": 8,
            "modalities": ["image", "text"],
        },
    )

    assert spec.modalities == ("text", "image")


def test_vector_index_names_are_identifier_safe() -> None:
    assert vector_index_name("Chunk", "text") == "vec_chunk_text"
    assert vector_index_name("Figure", "image") == "vec_figure_image"
    assert vector_index_name("Note", "text_v2") == "vec_note_text_v2"
    with pytest.raises(EmbeddingRegistryError):
        vector_index_name("Author", "text")
    with pytest.raises(EmbeddingRegistryError):
        vector_index_name("Chunk", "bad-name")


@pytest.mark.parametrize(
    "name",
    [
        "",
        "Text",
        "text-v2",
        "1text",
        "text v2",
        "text.v2",
        "text/2",
        "a" * 33,
    ],
)
def test_space_names_must_be_identifier_safe(name: str) -> None:
    with pytest.raises(EmbeddingRegistryError, match="identifier fragment|Duplicate"):
        parse_space_spec(name, TEXT_SPACE)


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        json.dumps({"text": "not an object"}),
        json.dumps({"text": {**TEXT_SPACE, "unknown": 1}}),
    ],
)
def test_malformed_registry_is_rejected(raw: str) -> None:
    with pytest.raises(EmbeddingRegistryError):
        parse_embedding_spaces(raw)


def test_duplicate_json_keys_are_rejected() -> None:
    raw = (
        '{"text": {"provider":"fake","model":"m","dims":4,"modalities":["text"]},'
        ' "text": {"provider":"fake","model":"m","dims":4,"modalities":["text"]}}'
    )
    with pytest.raises(EmbeddingRegistryError, match="Duplicate embedding space"):
        parse_embedding_spaces(raw)


@pytest.mark.parametrize("field", ["provider", "model", "dims", "modalities"])
def test_missing_required_fields_are_rejected(field: str) -> None:
    spec: dict[str, Any] = dict(TEXT_SPACE)
    del spec[field]
    with pytest.raises(EmbeddingRegistryError, match=f"missing required fields: {field}"):
        parse_space_spec("text", spec)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("provider", ""),
        ("provider", 123),
        ("provider", "Bad-Provider"),
        ("provider", "provider name"),
        ("model", ""),
        ("model", "bad model"),
        ("model", 5),
        ("version", ""),
        ("version", "v 1"),
        ("version", 2),
    ],
)
def test_invalid_provider_model_and_version_are_rejected(field: str, value: object) -> None:
    spec: dict[str, Any] = dict(TEXT_SPACE)
    spec[field] = value
    with pytest.raises(EmbeddingRegistryError):
        parse_space_spec("text", spec)


@pytest.mark.parametrize("dims", [0, -1, 1.5, "4", True, 4097])
def test_invalid_dimensions_are_rejected(dims: object) -> None:
    spec: dict[str, Any] = dict(TEXT_SPACE)
    spec["dims"] = dims
    with pytest.raises(EmbeddingRegistryError, match="dims"):
        parse_space_spec("text", spec)


@pytest.mark.parametrize(
    "modalities",
    [
        [],
        "text",
        ["text", "text"],
        ["audio"],
        ["text", 1],
        {"text": True},
    ],
)
def test_invalid_modalities_are_rejected(modalities: object) -> None:
    spec: dict[str, Any] = dict(TEXT_SPACE)
    spec["modalities"] = modalities
    with pytest.raises(EmbeddingRegistryError, match="modalit"):
        parse_space_spec("text", spec)


def test_registry_lookup_errors() -> None:
    registry = EmbeddingSpaceRegistry()
    with pytest.raises(KeyError):
        registry.get("text")
    with pytest.raises(EmbeddingRegistryError, match="Unknown embedding space"):
        registry.require("text")
    with pytest.raises(EmbeddingRegistryError, match="Unknown vector label"):
        registry.for_label("Author")


def test_settings_parses_embedding_spaces_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in list(os.environ):
        if key.upper().startswith("EULE_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv(
        "EULE_EMBEDDING_SPACES",
        _registry_json(text=TEXT_SPACE, image=IMAGE_SPACE),
    )

    settings = Settings(_env_file=None)

    assert set(settings.embedding_spaces) == {"text", "image"}
    registry = parse_embedding_spaces(settings.embedding_spaces)
    assert registry.require("text").dims == 4
    assert registry.require("image").modalities == ("text", "image")


def test_settings_rejects_invalid_embedding_spaces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in list(os.environ):
        if key.upper().startswith("EULE_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_EMBEDDING_SPACES", "{bad")

    with pytest.raises(ValidationError, match="EULE_EMBEDDING_SPACES"):
        Settings(_env_file=None)

    monkeypatch.setenv(
        "EULE_EMBEDDING_SPACES",
        _registry_json(text={"provider": "fake", "model": "m", "dims": 0, "modalities": ["text"]}),
    )
    with pytest.raises(ValidationError, match="dims"):
        Settings(_env_file=None)


def test_settings_embedding_http_adapter_defaults_and_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in list(os.environ):
        if key.upper().startswith("EULE_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")

    defaults = Settings(_env_file=None)
    assert defaults.embedding_spaces == {}
    assert defaults.embedding_api_url is None
    assert defaults.embedding_api_key is None
    assert defaults.embedding_timeout_seconds == 60.0
    assert defaults.embedding_max_response_bytes == 20 * 1024 * 1024
    assert defaults.embedding_max_retries == 3
    assert defaults.embedding_retry_base_delay_seconds == 1.0
    assert defaults.embedding_max_retry_delay_seconds == 30.0
    assert defaults.embedding_batch_size == 64

    monkeypatch.setenv("EULE_EMBEDDING_API_URL", "https://embed.example/v1/")
    monkeypatch.setenv("EULE_EMBEDDING_API_KEY", " super-secret-key ")
    monkeypatch.setenv("EULE_EMBEDDING_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("EULE_EMBEDDING_MAX_RESPONSE_BYTES", "4096")
    monkeypatch.setenv("EULE_EMBEDDING_MAX_RETRIES", "5")
    monkeypatch.setenv("EULE_EMBEDDING_RETRY_BASE_DELAY_SECONDS", "0.25")
    monkeypatch.setenv("EULE_EMBEDDING_MAX_RETRY_DELAY_SECONDS", "45")
    monkeypatch.setenv("EULE_EMBEDDING_BATCH_SIZE", "16")
    configured = Settings(_env_file=None)

    assert configured.embedding_api_url == "https://embed.example/v1"
    assert configured.embedding_api_key is not None
    assert configured.embedding_api_key.get_secret_value() == " super-secret-key "
    assert configured.embedding_timeout_seconds == 12.5
    assert configured.embedding_max_response_bytes == 4096
    assert configured.embedding_max_retries == 5
    assert configured.embedding_retry_base_delay_seconds == 0.25
    assert configured.embedding_max_retry_delay_seconds == 45.0
    assert configured.embedding_batch_size == 16
    assert "super-secret-key" not in repr(configured)
    assert "super-secret-key" not in str(configured)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("EULE_EMBEDDING_API_URL", "not-a-url"),
        ("EULE_EMBEDDING_TIMEOUT_SECONDS", "0"),
        ("EULE_EMBEDDING_MAX_RESPONSE_BYTES", "0"),
        ("EULE_EMBEDDING_MAX_RETRIES", "-1"),
        ("EULE_EMBEDDING_RETRY_BASE_DELAY_SECONDS", "-1"),
        ("EULE_EMBEDDING_MAX_RETRY_DELAY_SECONDS", "-1"),
        ("EULE_EMBEDDING_BATCH_SIZE", "0"),
    ],
)
def test_invalid_embedding_http_settings_are_rejected(
    name: str,
    value: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in list(os.environ):
        if key.upper().startswith("EULE_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_blank_embedding_api_settings_are_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.upper().startswith("EULE_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")
    monkeypatch.setenv("EULE_EMBEDDING_API_URL", "  ")
    monkeypatch.setenv("EULE_EMBEDDING_API_KEY", "  ")

    settings = Settings(_env_file=None)

    assert settings.embedding_api_url is None
    assert settings.embedding_api_key is None
