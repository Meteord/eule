---
# https://vitepress.dev/reference/default-theme-home-page
layout: home

hero:
    name: "Eule"
    text: "Local research knowledge base"
    tagline: Papers, notes and figures in one knowledge graph — parsed, linked and searchable from natural language.
    actions:
        - theme: brand
          text: Using Eule
          link: /guide/
        - theme: alt
          text: Operations
          link: /operations/
        - theme: alt
          text: Architecture
          link: /architecture

features:
    - icon:
          src: /icons/graph.svg
          alt: ""
          width: "32"
          height: "32"
          wrap: true
      title: Knowledge graph
      details: Papers, authors, sections, chunks, figures, notes, categories and citations live in Neo4j, with notes and ratings kept separate from regenerable parsed content.
      link: /guide/papers
    - icon:
          src: /icons/search.svg
          alt: ""
          width: "32"
          height: "32"
          wrap: true
      title: Hybrid retrieval
      details: Full-text search and multi-space vector search are fused with Reciprocal Rank Fusion, over text, notes and figures alike.
      link: /guide/search
    - icon:
          src: /icons/figure.svg
          alt: ""
          width: "32"
          height: "32"
          wrap: true
      title: Figures as first-class results
      details: Figure crops are indexed both by caption and OCR text and by a multimodal image embedding, so text queries find figures by wording or visual content.
      link: /guide/search
    - icon:
          src: /icons/home.svg
          alt: ""
          width: "32"
          height: "32"
          wrap: true
      title: Local and private
      details: Runs on your own machine with Podman for Neo4j, RustFS and GROBID. The API binds to localhost only and is unauthenticated in the first iteration.
      link: /operations/
---
