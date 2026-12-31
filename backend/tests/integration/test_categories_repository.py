import uuid
from typing import Any

import pytest

from app.graph.categories import (
    CategoriesRepository,
    CategoryCreateInput,
    CategoryHasChildrenError,
    CategoryHierarchyCycleError,
    CategoryTargetNotFoundError,
    CategoryUpdateInput,
    CategoryValidationError,
)
from app.graph.driver import Neo4jClient
from app.graph.notes import NoteCreateInput, NoteParent, NotesRepository
from app.graph.papers import PapersRepository, PaperUpsertInput
from app.graph.schema import LOCAL_USER_ID, apply_schema

pytestmark = pytest.mark.integration


@pytest.fixture
def repository(neo4j_client: Neo4jClient) -> CategoriesRepository:
    apply_schema(neo4j_client)
    return CategoriesRepository(neo4j_client)


@pytest.fixture
def papers(neo4j_client: Neo4jClient, repository: CategoriesRepository) -> PapersRepository:
    return PapersRepository(neo4j_client)


@pytest.fixture
def notes(neo4j_client: Neo4jClient, repository: CategoriesRepository) -> NotesRepository:
    return NotesRepository(neo4j_client)


def _category(
    repository: CategoriesRepository,
    name: str,
    *,
    description: str | None = None,
    parent_id: str | None = None,
) -> str:
    return repository.create(
        CategoryCreateInput(name=name, description=description, parent_id=parent_id)
    ).id


def test_create_update_tree_and_descendant_traversal(repository: CategoriesRepository) -> None:
    root = repository.create(CategoryCreateInput(name="Machine learning", description="ML topics"))
    assert str(uuid.UUID(root.id)) == root.id
    assert root.name == "Machine learning"
    assert root.description == "ML topics"
    assert root.parent_id is None
    assert repository.get(root.id) == root

    child = repository.create(
        CategoryCreateInput(name="Model training", description="Training", parent_id=root.id)
    )
    grandchild = repository.create(CategoryCreateInput(name="Optimizers", parent_id=child.id))
    sibling = repository.create(CategoryCreateInput(name="Evaluation"))
    assert child.parent_id == root.id
    assert grandchild.parent_id == child.id
    assert sibling.parent_id is None

    tree = repository.list_tree()
    assert [node.category.id for node in tree] == [sibling.id, root.id]
    root_node = tree[1]
    assert [node.category.id for node in root_node.children] == [child.id]
    assert [node.category.id for node in root_node.children[0].children] == [grandchild.id]
    assert repository.list_all() == tuple(
        sorted(
            (root, child, grandchild, sibling),
            key=lambda record: (record.name.lower(), record.id),
        )
    )

    assert set(repository.descendant_ids(root.id)) == {root.id, child.id, grandchild.id}
    assert set(repository.descendant_ids(root.id, include_self=False)) == {
        child.id,
        grandchild.id,
    }
    assert set(repository.descendant_ids(child.id)) == {child.id, grandchild.id}
    assert set(repository.descendant_ids(grandchild.id)) == {grandchild.id}
    assert set(repository.descendant_ids(grandchild.id, include_self=False)) == set()
    with pytest.raises(CategoryTargetNotFoundError) as exc_info:
        repository.descendant_ids("missing")
    assert exc_info.value.details == {"target": "category", "id": "missing"}

    updated = repository.update(
        child.id,
        CategoryUpdateInput(name="Training", set_description=True, description="Updated"),
    )
    assert updated is not None
    assert updated.name == "Training"
    assert updated.description == "Updated"
    assert updated.parent_id == root.id

    cleared = repository.update(
        child.id, CategoryUpdateInput(set_description=True, description=None)
    )
    assert cleared is not None
    assert cleared.description is None
    stored = repository.get(child.id)
    assert stored is not None
    assert stored.description is None

    moved = repository.update(
        grandchild.id, CategoryUpdateInput(parent_id=root.id, set_parent=True)
    )
    assert moved is not None and moved.parent_id == root.id
    assert set(repository.descendant_ids(child.id)) == {child.id}
    assert set(repository.descendant_ids(root.id)) == {root.id, child.id, grandchild.id}

    rooted = repository.update(child.id, CategoryUpdateInput(parent_id=None, set_parent=True))
    assert rooted is not None and rooted.parent_id is None
    assert set(repository.descendant_ids(root.id)) == {root.id, grandchild.id}
    assert set(repository.descendant_ids(child.id)) == {child.id}

    noop = repository.update(child.id, CategoryUpdateInput())
    assert noop == rooted
    assert repository.update("missing", CategoryUpdateInput(name="New")) is None


def test_create_and_reparent_reject_self_parent_cycles_and_bad_inputs(
    repository: CategoriesRepository,
) -> None:
    a = _category(repository, "A")
    b = _category(repository, "B", parent_id=a)
    c = _category(repository, "C", parent_id=b)
    d = _category(repository, "D")

    with pytest.raises(CategoryValidationError, match="own parent") as exc_info:
        repository.update(a, CategoryUpdateInput(parent_id=a, set_parent=True))
    assert exc_info.value.details == {"id": a, "reason": "self_parent"}

    for target in (b, c):
        with pytest.raises(CategoryHierarchyCycleError) as exc_info:
            repository.update(a, CategoryUpdateInput(parent_id=target, set_parent=True))
        assert exc_info.value.details == {"id": a, "parent_id": target}

    with pytest.raises(CategoryHierarchyCycleError):
        repository.update(b, CategoryUpdateInput(parent_id=c, set_parent=True))

    fetched_a = repository.get(a)
    fetched_b = repository.get(b)
    fetched_c = repository.get(c)
    fetched_d = repository.get(d)
    assert fetched_a is not None and fetched_a.parent_id is None
    assert fetched_b is not None and fetched_b.parent_id == a
    assert fetched_c is not None and fetched_c.parent_id == b
    assert fetched_d is not None and fetched_d.parent_id is None
    assert set(repository.descendant_ids(a)) == {a, b, c}

    reparented = repository.update(d, CategoryUpdateInput(parent_id=a, set_parent=True))
    assert reparented is not None and reparented.parent_id == a
    assert set(repository.descendant_ids(a)) == {a, b, c, d}

    with pytest.raises(CategoryTargetNotFoundError) as exc_info:
        repository.create(CategoryCreateInput(name="Orphan", parent_id="missing-parent"))
    assert exc_info.value.details == {"target": "category", "id": "missing-parent"}
    with pytest.raises(CategoryTargetNotFoundError) as exc_info:
        repository.update(d, CategoryUpdateInput(parent_id="missing-parent", set_parent=True))
    assert exc_info.value.details == {"target": "category", "id": "missing-parent"}

    with pytest.raises(CategoryValidationError):
        repository.create(CategoryCreateInput(name="   "))
    with pytest.raises(CategoryValidationError):
        repository.create(CategoryCreateInput(name="X", parent_id="  "))
    with pytest.raises(CategoryValidationError):
        repository.update(a, CategoryUpdateInput(name=""))
    assert len(repository.list_all()) == 4


def test_membership_add_remove_is_idempotent_and_checks_targets(
    neo4j_client: Neo4jClient,
    repository: CategoriesRepository,
    papers: PapersRepository,
    notes: NotesRepository,
) -> None:
    paper = papers.upsert(PaperUpsertInput(title="Paper", status="ready")).paper
    note = notes.create(
        NoteCreateInput(
            kind="note",
            title="Note",
            body="Body",
            parent=NoteParent(type="paper", id=paper.id),
        ),
        user_id=LOCAL_USER_ID,
    )
    root = _category(repository, "Root")
    child = _category(repository, "Child", parent_id=root)

    repository.add_membership("paper", paper.id, root)
    repository.add_membership("paper", paper.id, root)
    assert repository.category_ids_for_target("paper", paper.id) == (root,)
    count_rows = neo4j_client.query(
        "MATCH (:Paper {id: $id})-[r:IN_CATEGORY]->(:Category {id: $category}) "
        "RETURN count(r) AS count",
        {"id": paper.id, "category": root},
    )
    assert count_rows[0]["count"] == 1

    repository.add_membership("paper", paper.id, child)
    assert repository.category_ids_for_target("paper", paper.id) == tuple(sorted([root, child]))
    assert repository.category_ids_for_targets("paper", [paper.id, "missing-paper"]) == {
        paper.id: tuple(sorted([root, child])),
        "missing-paper": (),
    }

    repository.remove_membership("paper", paper.id, root)
    repository.remove_membership("paper", paper.id, root)
    assert repository.category_ids_for_target("paper", paper.id) == (child,)
    repository.remove_membership("paper", paper.id, child)
    assert repository.category_ids_for_target("paper", paper.id) == ()

    repository.add_membership("note", note.id, root)
    repository.add_membership("note", note.id, root)
    assert repository.category_ids_for_target("note", note.id) == (root,)
    repository.remove_membership("note", note.id, root)
    repository.remove_membership("note", note.id, root)
    assert repository.category_ids_for_target("note", note.id) == ()
    assert repository.category_ids_for_targets("note", [note.id]) == {note.id: ()}
    assert repository.category_ids_for_targets("paper", []) == {}

    for target_type, target_id, category_id, expected_target, expected_id in (
        ("paper", "missing-paper", root, "paper", "missing-paper"),
        ("note", "missing-note", root, "note", "missing-note"),
        ("paper", paper.id, "missing-category", "category", "missing-category"),
    ):
        for operation in (repository.add_membership, repository.remove_membership):
            with pytest.raises(CategoryTargetNotFoundError) as exc_info:
                operation(target_type, target_id, category_id)
            assert exc_info.value.details == {
                "target": expected_target,
                "id": expected_id,
            }

    assert repository.category_ids_for_target("paper", paper.id) == ()
    assert repository.category_ids_for_target("note", note.id) == ()
    bad_target: Any = "author"
    with pytest.raises(CategoryValidationError):
        repository.add_membership(bad_target, paper.id, root)


def test_delete_policy_blocks_parents_and_removes_only_leaf_memberships(
    neo4j_client: Neo4jClient,
    repository: CategoriesRepository,
    papers: PapersRepository,
    notes: NotesRepository,
) -> None:
    paper = papers.upsert(PaperUpsertInput(title="Paper", status="ready")).paper
    note = notes.create(
        NoteCreateInput(
            kind="note",
            title="Note",
            body="Body",
            parent=NoteParent(type="paper", id=paper.id),
        ),
        user_id=LOCAL_USER_ID,
    )
    root = _category(repository, "Root")
    child = _category(repository, "Child", parent_id=root)
    leaf = _category(repository, "Leaf", parent_id=child)

    repository.add_membership("paper", paper.id, leaf)
    repository.add_membership("note", note.id, leaf)
    repository.add_membership("paper", paper.id, root)

    with pytest.raises(CategoryHasChildrenError) as exc_info:
        repository.delete(root)
    assert exc_info.value.details == {"id": root, "child_ids": [child]}
    assert repository.get(root) is not None
    assert repository.get(child) is not None
    assert repository.get(leaf) is not None

    with pytest.raises(CategoryHasChildrenError) as exc_info:
        repository.delete(child)
    assert exc_info.value.details == {"id": child, "child_ids": [leaf]}
    assert papers.get(paper.id) is not None
    assert notes.get(note.id) is not None

    assert repository.delete(leaf) is True
    assert repository.get(leaf) is None
    assert repository.delete(leaf) is False

    leaf_edges = neo4j_client.query(
        "MATCH ()-[r]->(:Category {id: $id}) RETURN count(r) AS count",
        {"id": leaf},
    )
    assert leaf_edges[0]["count"] == 0
    assert papers.get(paper.id) == paper
    assert notes.get(note.id) == note
    assert repository.category_ids_for_target("paper", paper.id) == (root,)
    assert repository.category_ids_for_target("note", note.id) == ()

    with pytest.raises(CategoryHasChildrenError):
        repository.delete(root)
    assert repository.delete(child) is True
    assert repository.delete(root) is True
    assert repository.get(root) is None
    assert papers.get(paper.id) == paper
    assert notes.get(note.id) == note


def test_list_papers_filter_includes_category_subtree(
    repository: CategoriesRepository,
    papers: PapersRepository,
) -> None:
    root = _category(repository, "Root")
    child = _category(repository, "Child", parent_id=root)
    grandchild = _category(repository, "Grandchild", parent_id=child)
    sibling = _category(repository, "Sibling")

    p_root = papers.upsert(PaperUpsertInput(title="Root paper", status="ready")).paper
    p_child = papers.upsert(PaperUpsertInput(title="Child paper", status="ready")).paper
    p_grand = papers.upsert(PaperUpsertInput(title="Grandchild paper", status="stub")).paper
    p_sibling = papers.upsert(PaperUpsertInput(title="Sibling paper", status="ready")).paper
    p_none = papers.upsert(PaperUpsertInput(title="Uncategorized paper", status="ready")).paper
    p_both = papers.upsert(PaperUpsertInput(title="Multi-category paper", status="ready")).paper

    repository.add_membership("paper", p_root.id, root)
    repository.add_membership("paper", p_child.id, child)
    repository.add_membership("paper", p_grand.id, grandchild)
    repository.add_membership("paper", p_sibling.id, sibling)
    repository.add_membership("paper", p_both.id, root)
    repository.add_membership("paper", p_both.id, child)

    root_page = papers.list(category=root, limit=100)
    assert root_page.total == 4
    assert {item.id for item in root_page.items} == {
        p_root.id,
        p_child.id,
        p_grand.id,
        p_both.id,
    }

    child_page = papers.list(category=child, limit=100)
    assert child_page.total == 3
    assert {item.id for item in child_page.items} == {p_child.id, p_grand.id, p_both.id}

    grand_page = papers.list(category=grandchild, limit=100)
    assert grand_page.total == 1
    assert grand_page.items[0].id == p_grand.id

    sibling_page = papers.list(category=sibling, limit=100)
    assert sibling_page.total == 1
    assert sibling_page.items[0].id == p_sibling.id

    assert papers.list(category="missing-category", limit=100).total == 0

    paged = papers.list(category=root, status="ready", limit=2, offset=0)
    paged_second = papers.list(category=root, status="ready", limit=2, offset=2)
    assert paged.total == paged_second.total == 3
    assert len(paged.items) == 2
    assert len(paged_second.items) == 1
    assert {item.id for item in (*paged.items, *paged_second.items)} == {
        p_root.id,
        p_child.id,
        p_both.id,
    }
    assert p_none.id not in {item.id for item in root_page.items}
    assert p_sibling.id not in {item.id for item in root_page.items}
