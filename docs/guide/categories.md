---
title: Categories & ratings
description: Organize papers and notes with a hierarchical taxonomy and relevance ratings.
---

# Categories & ratings

## Categories

Categories are topics in a hierarchical taxonomy, for example "model training" with subcategories. Each category has an `id`, `name` and optional `description`, and can be nested via `SUBCATEGORY_OF` (child → parent). Both papers and notes belong to categories via `IN_CATEGORY`.

The API is under `/api/v1`:

- `POST /api/v1/categories` creates a category (`201`) with `{"name", "description"?, "parent_id"?}` and returns `{"id", "name", "description", "parent_id"}`.
- `GET /api/v1/categories` returns the whole tree: `{"items": [...], "total"}` where the items are root categories and every node has `{"id", "name", "description", "parent_id", "children": [...]}`.
- `PATCH /api/v1/categories/{id}` partially updates `name`, `description` or `parent_id`. Omitted fields stay unchanged; an explicit `null` clears `description` or moves the category to the root. Explicit `null` for `name` is rejected.
- `DELETE /api/v1/categories/{id}` deletes a leaf category.

### Tree rules

A category has at most one parent. Setting a category as its own parent is rejected (`422 validation_error` with `reason: "self_parent"`), and reparenting that would create a cycle returns `409 category_hierarchy_cycle` with the category and proposed parent ids. Unknown parent categories return `404`.

### Deleting categories

Deleting a category is only allowed for a **leaf** (no child categories). While children exist, `DELETE /api/v1/categories/{id}` returns `409` with error code `category_has_children` and the child category ids in `details.child_ids`. Delete or reparent the children first.

Deleting a leaf removes its `SUBCATEGORY_OF` parent link and all `IN_CATEGORY` membership edges, but **never deletes papers or notes**. Those remain intact and simply lose that category membership.

### Membership

Add or remove a category on a paper or note with:

- `POST /api/v1/papers/{id}/categories/{categoryId}`
- `DELETE /api/v1/papers/{id}/categories/{categoryId}`
- `POST /api/v1/notes/{id}/categories/{categoryId}`
- `DELETE /api/v1/notes/{id}/categories/{categoryId}`

All four return `204` and are idempotent in effect: adding an existing membership or removing a missing one succeeds without creating duplicate or broken edges. A missing paper, note or category returns the `404` error envelope (`code: "not_found"` with `details.target` and `details.id`).

### Reading categories

- `GET /api/v1/papers/{id}` and `GET /api/v1/notes/{id}` include `category_ids` for the item.
- `GET /api/v1/notes?parent=...` list items include `category_ids` too.
- `GET /api/v1/papers?category=<category_id>` filters papers by a category **including all its descendants**, so selecting a parent topic also finds papers in subcategories. An unknown category id yields an empty page.
- The `/categories` page in the SPA shows the category tree and the papers in each category.

## Ratings

Each paper and note can carry one relevance rating from you: an integer from 1 to 5, stored on a `RATED` relationship to the acting user (the seeded local user until authentication exists). Ratings are set with:

- `PUT /api/v1/papers/{id}/rating`
- `PUT /api/v1/notes/{id}/rating`

with the payload `{ "relevance": 1..5 }`. A successful request returns `200` with `{"relevance", "created_at"}`. Updating a rating overwrites the existing edge's `relevance` and `created_at`; there is always at most one `RATED` edge per user and paper/note. Values outside 1–5 or non-integers return `422 validation_error`; a missing paper or note returns `404 not_found`.

`GET /api/v1/papers/{id}`, `GET /api/v1/papers` items, `GET /api/v1/notes/{id}` and `GET /api/v1/notes?parent=...` items include `rating` — the acting user's relevance score, or `null` when unrated.

In the first iteration there is one seeded local user, and all notes and ratings belong to them. Ratings are user data: re-ingesting a paper never touches them. When a stub paper is merged into another paper, categories move and deduplicate, and ratings move to the target; if the same user rated both papers, the most recent rating wins (ties keep the target's rating) and the discarded rating is reported in the merge summary ([Papers](./papers.md#identity-and-duplicates)).
