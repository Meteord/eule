---
title: Categories & ratings
description: Organize papers and notes with a hierarchical taxonomy and relevance ratings.
---

# Categories & ratings

## Categories

Categories are topics in a hierarchical taxonomy, for example "model training" with subcategories. Categories can be nested via `SUBCATEGORY_OF`, and both papers and notes belong to categories via `IN_CATEGORY`.

- `GET/POST /api/v1/categories`, `PATCH/DELETE /api/v1/categories/{id}` manage the taxonomy.
- Membership is set with `POST/DELETE /api/v1/papers/{id}/categories/{categoryId}` and the equivalent for notes.
- The `/categories` page in the SPA shows the category tree and the papers in each category.
- Search can filter by category **including its descendants**, so selecting a parent topic also finds items in subcategories.

## Ratings

Each paper and note can carry one relevance rating from you: an integer from 1 to 5, stored on a `RATED` relationship to the local user. Ratings are set with:

- `PUT /api/v1/papers/{id}/rating`
- `PUT /api/v1/notes/{id}/rating`

with the payload `{ "relevance": 1..5 }`. In the first iteration there is one seeded local user, and all notes and ratings belong to them. Ratings are user data: re-ingesting a paper never touches them.
