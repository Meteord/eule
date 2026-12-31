from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from app.search.backfill import (
    EmbeddingBackfillJobHandler,
    EmbeddingBackfillService,
)
from app.search.provider import (
    EmbeddingConfigurationError,
    EmbeddingDimensionError,
    EmbeddingPermanentError,
    EmbeddingProviders,
    EmbeddingTransientError,
    ImageInput,
    TextInput,
)
from app.search.registry import EmbeddingRegistryError, parse_embedding_spaces
from app.search.service import (
    EmbeddingService,
    chunk_embedding_text,
    compose_embedding_text,
    figure_text_embedding_text,
    note_embedding_text,
    paper_embedding_text,
)
from app.storage import FilesystemBlobStore
from app.workers.jobs import JobRecord, PermanentJobError, TransientJobError
from tests.embedding_fakes import FakeEmbeddingProvider, FakeVectorStore

TEXT: dict[str, Any] = {
    "provider": "fake",
    "model": "text-model",
    "version": "1",
    "dims": 4,
    "modalities": ["text"],
}
IMAGE: dict[str, Any] = {
    "provider": "fake",
    "model": "mm-model",
    "version": "2",
    "dims": 4,
    "modalities": ["text", "image"],
}


def _registry(spaces: Mapping[str, Any] | None = None):
    return parse_embedding_spaces({"text": TEXT, "image": IMAGE} if spaces is None else spaces)


def _service(
    store: FakeVectorStore,
    provider: FakeEmbeddingProvider,
    *,
    registry=None,
    blob_store=None,
    batch_size: int | None = None,
) -> EmbeddingService:
    resolved_registry = registry or _registry()
    return EmbeddingService(
        registry=resolved_registry,
        providers=EmbeddingProviders({provider.name: provider}),
        store=store,
        blob_store=blob_store,
        batch_size=batch_size,
    )


def _input_text(call, index: int = 0) -> str:
    item = call.inputs[index]
    assert isinstance(item, TextInput)
    return item.text


def _job() -> JobRecord:
    return JobRecord(
        id="job-1",
        paper_id="embedding-backfill",
        stage="embed",
        state="running",
        attempt_count=1,
        max_attempts=3,
        last_error=None,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
        started_at="2026-01-01T00:00:00+00:00",
        finished_at=None,
        next_attempt_at=None,
        kind="embedding_backfill",
    )


def test_embedding_input_composition() -> None:
    assert compose_embedding_text("a", None, " ", "b") == "a\n\nb"
    assert (
        chunk_embedding_text(
            paper_title="Paper title",
            section_title="Methods",
            chunk_text="Chunk text",
        )
        == "Paper title\n\nMethods\n\nChunk text"
    )
    assert paper_embedding_text(title="Title", abstract="Abstract") == "Title\n\nAbstract"
    assert note_embedding_text(title="Title", body="Body") == "Title\n\nBody"
    assert figure_text_embedding_text(caption="Caption", ocr_text="OCR") == "Caption\n\nOCR"


def test_embed_note_writes_only_text_spaces_with_document_task() -> None:
    store = FakeVectorStore()
    store.add_note("n1", title="Claim title", body="Claim body")
    provider = FakeEmbeddingProvider()
    service = _service(store, provider)

    summary = service.embed_note("n1", title="Claim title", body="Claim body")

    assert summary.total_embedded == 1
    assert summary.embedded_for("Note", "text") == 1
    assert store.vector_for("Note", "text", "n1") is not None
    assert store.vector_for("Note", "image", "n1") is None
    assert store.meta_for("Note", "n1") == {"text": "fake/text-model@1"}
    assert len(provider.calls) == 1
    call = provider.calls[0]
    assert call.space == "text"
    assert call.task == "document"
    assert _input_text(call) == "Claim title\n\nClaim body"


def test_embed_note_without_spaces_or_text_is_noop() -> None:
    store = FakeVectorStore()
    store.add_note("n1")
    provider = FakeEmbeddingProvider()
    empty = EmbeddingService(
        registry=_registry({}),
        providers=EmbeddingProviders({"fake": provider}),
        store=store,
    )
    assert empty.embed_note("n1", title="T", body="B").total_embedded == 0

    service = _service(store, provider)
    assert service.embed_note("n1", title="  ", body=" ").total_embedded == 0
    assert provider.calls == []


def test_embed_paper_and_chunks_include_context() -> None:
    store = FakeVectorStore()
    store.add_paper("p1", title="Paper title", abstract="Paper abstract")
    store.add_chunk(
        "c1",
        text="Chunk text",
        paper_title="Paper title",
        section_title="Methods",
    )
    provider = FakeEmbeddingProvider()
    service = _service(store, provider)

    paper_summary = service.embed_paper("p1")
    chunk_summary = service.embed_chunks("p1")

    assert paper_summary.embedded_for("Paper", "text") == 1
    assert chunk_summary.embedded_for("Chunk", "text") == 1
    paper_input = _input_text(provider.calls[0])
    chunk_input = _input_text(provider.calls[1])
    assert paper_input == "Paper title\n\nPaper abstract"
    assert chunk_input == "Paper title\n\nMethods\n\nChunk text"
    assert store.meta_for("Paper", "p1") == {"text": "fake/text-model@1"}
    assert store.meta_for("Chunk", "c1") == {"text": "fake/text-model@1"}


def test_embed_figures_text_and_image_crops(tmp_path: Path) -> None:
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    crop_key = blob_store.put_bytes(b"png-crop-bytes")
    store = FakeVectorStore()
    store.add_figure(
        "f1",
        caption="Figure caption",
        ocr_text="Figure OCR",
        image_blob=crop_key,
    )
    store.add_figure("f2", caption=None, ocr_text=None, image_blob=None)
    provider = FakeEmbeddingProvider()
    service = _service(store, provider, blob_store=blob_store)

    summary = service.embed_figures()

    assert summary.embedded_for("Figure", "text") == 1
    assert summary.embedded_for("Figure", "image") == 1
    assert summary.skipped == 2
    assert store.vector_for("Figure", "text", "f1") is not None
    assert store.vector_for("Figure", "image", "f1") is not None
    assert store.vector_for("Figure", "text", "f2") is None
    assert store.meta_for("Figure", "f1") == {
        "text": "fake/text-model@1",
        "image": "fake/mm-model@2",
    }
    text_calls = [
        call for call in provider.calls if call.task == "document" and call.space == "text"
    ]
    image_calls = [call for call in provider.calls if call.space == "image"]
    assert _input_text(text_calls[0]) == "Figure caption\n\nFigure OCR"
    assert len(image_calls) == 1
    assert isinstance(image_calls[0].inputs[0], ImageInput)
    assert image_calls[0].inputs[0].data == b"png-crop-bytes"
    assert image_calls[0].inputs[0].mime_type == "image/png"


def test_embed_figures_without_image_space_is_text_only(tmp_path: Path) -> None:
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    crop_key = blob_store.put_bytes(b"crop")
    store = FakeVectorStore()
    store.add_figure("f1", caption="Caption", image_blob=crop_key)
    provider = FakeEmbeddingProvider()
    service = _service(store, provider, registry=_registry({"text": TEXT}), blob_store=blob_store)

    summary = service.embed_figures()

    assert summary.total_embedded == 1
    assert store.vector_for("Figure", "text", "f1") is not None
    assert {call.space for call in provider.calls} == {"text"}


def test_embed_figures_image_space_requires_blob_store(tmp_path: Path) -> None:
    store = FakeVectorStore()
    store.add_figure("f1", caption="Caption", image_blob="key")
    provider = FakeEmbeddingProvider()
    service = _service(store, provider, registry=_registry({"image": IMAGE}))

    with pytest.raises(EmbeddingConfigurationError, match="requires a blob store"):
        service.embed_figures()


def test_embed_spaces_batches_provider_calls_and_writes() -> None:
    store = FakeVectorStore()
    for index in range(5):
        store.add_chunk(f"c{index}", text=f"Chunk {index}")
    provider = FakeEmbeddingProvider(max_batch_size=2)
    service = _service(store, provider, registry=_registry({"text": TEXT}))

    summary = service.embed_chunks()

    assert summary.total_embedded == 5
    assert [len(call.inputs) for call in provider.calls] == [2, 2, 1]
    assert [len(ids) for _, _, ids in store.write_calls] == [2, 2, 1]


def test_embed_query_uses_query_task_hint_and_validates_space() -> None:
    store = FakeVectorStore()
    provider = FakeEmbeddingProvider()
    service = _service(store, provider, registry=_registry({"text": TEXT}))

    vector = service.embed_query("text", "find this")

    assert len(vector) == 4
    assert len(provider.calls) == 1
    assert provider.calls[0].task == "query"
    assert _input_text(provider.calls[0]) == "find this"

    with pytest.raises(ValueError, match="must not be blank"):
        service.embed_query("text", "  ")

    image_only = parse_embedding_spaces(
        {"image": {"provider": "fake", "model": "m", "dims": 4, "modalities": ["image"]}}
    )
    service_image_only = _service(store, provider, registry=image_only)
    with pytest.raises(EmbeddingConfigurationError, match="does not accept text queries"):
        service_image_only.embed_query("image", "query")


def test_service_validates_provider_dimensions_before_writing() -> None:
    store = FakeVectorStore()
    store.add_note("n1")
    provider = FakeEmbeddingProvider(response_dimensions=3)
    service = _service(store, provider, registry=_registry({"text": TEXT}))

    with pytest.raises(EmbeddingDimensionError):
        service.embed_note("n1", title="Title", body="Body")

    assert store.vector_for("Note", "text", "n1") is None
    assert store.write_calls == []


def test_service_propagates_provider_failure() -> None:
    store = FakeVectorStore()
    store.add_note("n1")
    provider = FakeEmbeddingProvider(errors=[EmbeddingTransientError("temporary")])
    service = _service(store, provider, registry=_registry({"text": TEXT}))

    with pytest.raises(EmbeddingTransientError, match="temporary"):
        service.embed_note("n1", title="Title", body="Body")
    assert store.vector_for("Note", "text", "n1") is None


def _populated_store_and_blob(tmp_path: Path):
    blob_store = FilesystemBlobStore(tmp_path / "blobs")
    crop_key = blob_store.put_bytes(b"crop")
    store = FakeVectorStore()
    store.add_paper("p1", title="Paper", abstract="Abstract")
    store.add_chunk("c1", text="Chunk", paper_title="Paper", section_title="Intro")
    store.add_note("n1", title="Note", body="Body")
    store.add_figure("f1", caption="Caption", ocr_text="OCR", image_blob=crop_key)
    return store, blob_store


def test_backfill_repairs_missing_and_stale_vectors_idempotently(tmp_path: Path) -> None:
    store, blob_store = _populated_store_and_blob(tmp_path)
    provider = FakeEmbeddingProvider()
    service = _service(store, provider, blob_store=blob_store)
    backfill = EmbeddingBackfillService(service)

    # One note already current; one paper vector stale.
    service.embed_note("n1", title="Note", body="Body")
    store.set_vector("Paper", "text", "p1", [0.0, 0.0, 0.0, 0.0])
    store.set_meta("Paper", "p1", {"text": "fake/old-model@1"})
    old_paper_vector = store.vector_for("Paper", "text", "p1")
    provider.calls.clear()

    first = backfill.run()

    text_report = first.space_report("text")
    image_report = first.space_report("image")
    assert text_report is not None and image_report is not None
    assert text_report.total_embedded == 3  # paper (stale), chunk, figure text
    assert image_report.total_embedded == 1
    assert first.total_embedded == 4
    assert store.vector_for("Paper", "text", "p1") != old_paper_vector
    assert store.meta_for("Paper", "p1") == {"text": "fake/text-model@1"}
    assert store.meta_for("Chunk", "c1") == {"text": "fake/text-model@1"}
    assert store.meta_for("Note", "n1") == {"text": "fake/text-model@1"}
    assert store.meta_for("Figure", "f1") == {
        "text": "fake/text-model@1",
        "image": "fake/mm-model@2",
    }
    note_snapshot = dict(store.notes["n1"].fields)
    paper_snapshot = dict(store.papers["p1"].fields)
    assert note_snapshot == {"title": "Note", "body": "Body"}
    assert paper_snapshot == {"title": "Paper", "abstract": "Abstract"}

    calls_after_first = len(provider.calls)
    second = backfill.run()

    assert second.total_embedded == 0
    assert len(provider.calls) == calls_after_first
    assert store.notes["n1"].fields == note_snapshot
    assert store.papers["p1"].fields == paper_snapshot


def test_backfill_re_embeds_missing_vector_with_current_meta_and_stale_meta_only(
    tmp_path: Path,
) -> None:
    store, blob_store = _populated_store_and_blob(tmp_path)
    provider = FakeEmbeddingProvider()
    service = _service(store, provider, blob_store=blob_store)
    service.embed_space("text")
    provider.calls.clear()

    # Missing vector despite matching metadata.
    store.vectors.pop(("Chunk", "text", "c1"))
    # Stale metadata with a present vector.
    store.set_meta("Note", "n1", {"text": "fake/old@1"})
    report = EmbeddingBackfillService(service).run(spaces=["text"])

    assert report.total_embedded == 2
    text_report = report.space_report("text")
    assert text_report is not None
    assert text_report.counts
    assert store.vector_for("Chunk", "text", "c1") is not None
    assert store.meta_for("Note", "n1") == {"text": "fake/text-model@1"}
    assert len(provider.calls) == 2


def test_adding_new_space_does_not_change_existing_vectors_or_meta(tmp_path: Path) -> None:
    store, blob_store = _populated_store_and_blob(tmp_path)
    provider = FakeEmbeddingProvider()
    service_v1 = _service(store, provider, blob_store=blob_store)
    service_v1.embed_space("text")
    existing_vector = store.vector_for("Note", "text", "n1")
    existing_meta = store.meta_for("Note", "n1")

    new_space: dict[str, Any] = {
        "provider": "fake",
        "model": "text-model-v2",
        "version": "1",
        "dims": 3,
        "modalities": ["text"],
    }
    registry_v2 = _registry({"text": TEXT, "text_v2": new_space})
    service_v2 = _service(store, provider, registry=registry_v2, blob_store=blob_store)
    report = EmbeddingBackfillService(service_v2).run(spaces=["text_v2"])

    assert report.total_embedded == 4  # paper, chunk, note, figure text
    assert report.space_report("text") is None
    assert store.vector_for("Note", "text", "n1") == existing_vector
    assert store.vector_for("Note", "text_v2", "n1") is not None
    assert len(store.vector_for("Note", "text_v2", "n1")) == 3
    assert store.meta_for("Note", "n1") == {
        "text": existing_meta["text"],
        "text_v2": "fake/text-model-v2@1",
    }
    assert store.vector_for("Figure", "text_v2", "f1") is not None


def test_backfill_rejects_unknown_space_name(tmp_path: Path) -> None:
    store, blob_store = _populated_store_and_blob(tmp_path)
    service = _service(store, FakeEmbeddingProvider(), blob_store=blob_store)
    with pytest.raises(EmbeddingRegistryError, match="Unknown embedding space"):
        EmbeddingBackfillService(service).run(spaces=["missing"])


def test_backfill_job_handler_maps_failures_and_records_report(tmp_path: Path) -> None:
    store, blob_store = _populated_store_and_blob(tmp_path)
    provider = FakeEmbeddingProvider()
    service = _service(store, provider, blob_store=blob_store)
    handler = EmbeddingBackfillJobHandler(service)
    job = _job()

    handler(job)
    assert handler.last_report is not None
    assert handler.last_report.total_embedded == 5

    provider.fail_with(EmbeddingTransientError("temporary"))
    store.vectors.clear()
    handler2 = EmbeddingBackfillJobHandler(service)
    with pytest.raises(TransientJobError, match="temporary"):
        handler2(job)

    provider.fail_with(EmbeddingPermanentError("bad request"))
    handler3 = EmbeddingBackfillJobHandler(service)
    with pytest.raises(PermanentJobError, match="bad request"):
        handler3(job)
