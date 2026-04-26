"""
Semantic Category Matcher
=========================
Uses a lightweight sentence-transformer model (all-MiniLM-L6-v2, ~80 MB) to
match free-text queries to OSM POI categories when keyword matching fails.

Design
------
- Model and category embeddings are computed **once at startup** and held in
  module-level globals.  Subsequent calls cost ~5 ms (CPU inference only).
- This module is imported lazily inside ``semantic_category_match()`` so that
  if sentence-transformers is not installed the rest of the parser still works
  — it simply skips the semantic fallback.
- Only used as a fallback when keyword matching returns zero categories, so
  the ~200 MB memory footprint is the only persistent cost.

Academic context
----------------
Reimplements the vocabulary-mismatch problem in information retrieval
(Furnas et al., 1987) using dense vector representations from a pre-trained
transformer (Wang et al., 2020 — "all-MiniLM-L6-v2").  Cosine similarity in
the embedding space acts as a semantic relevance score, complementing the
high-precision but low-recall keyword matching in the primary parser.

References
----------
Furnas, G. W., et al. (1987). The vocabulary problem in human-system
    communication. Communications of the ACM, 30(11), 964–971.
Wang, W., et al. (2020). MiniLM: Deep self-attention distillation for
    task-agnostic compression of pre-trained transformers. NeurIPS 2020.
"""

from __future__ import annotations

import logging
from typing import List, Tuple

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Category label corpus
# Each entry is (osm_category_key, descriptive_phrase).
# The descriptive phrase is what gets embedded — richer context gives better
# semantic alignment than the bare OSM key alone.
# ---------------------------------------------------------------------------

CATEGORY_DESCRIPTIONS: List[Tuple[str, str]] = [
    ("cafe", "cafe coffee shop espresso latte place to get a drink and sit"),
    ("restaurant", "restaurant dining place to eat a meal food eatery"),
    ("bar", "pub bar tavern place to get a beer pint drinks alcohol"),
    ("park", "park green space garden nature outdoor area for walking"),
    ("museum", "museum gallery art exhibition cultural heritage history"),
    ("gym", "gym fitness centre workout exercise sports facility"),
    ("library", "library bookshop books quiet place to read study"),
    ("shopping", "shop store retail shopping centre market place to buy things"),
    ("entertainment", "cinema theatre movie venue performance arts entertainment"),
    ("fast_food", "fast food takeaway burger chips quick bite grab and go"),
    ("bakery", "bakery bread pastry cake baked goods"),
    ("supermarket", "supermarket grocery store food shopping"),
    ("pharmacy", "pharmacy chemist medicine health drugstore"),
    ("hotel", "hotel accommodation place to stay overnight"),
    ("viewpoint", "viewpoint scenic view panorama lookout nice view"),
    ("playground", "playground children kids play area family"),
    ("sports", "sports centre swimming pool leisure centre athletics"),
    ("place_of_worship", "church mosque temple place of worship prayer religious"),
    ("toilets", "public toilets bathroom facilities"),
    ("atm", "ATM cash machine bank money"),
]

# OSM category keys — used for lookup after matching
CATEGORY_KEYS: List[str] = [c for c, _ in CATEGORY_DESCRIPTIONS]
CATEGORY_PHRASES: List[str] = [p for _, p in CATEGORY_DESCRIPTIONS]

# ---------------------------------------------------------------------------
# Module-level cache — loaded once, reused on every call
# ---------------------------------------------------------------------------
_model = None
_category_embeddings = None  # shape: (len(CATEGORY_DESCRIPTIONS), embedding_dim)


def _load_model():
    """Load sentence-transformer model and pre-compute category embeddings."""
    global _model, _category_embeddings

    if _model is not None:
        return  # already loaded

    try:
        from sentence_transformers import SentenceTransformer
        import numpy as np
    except ImportError:
        logger.warning(
            "[SemanticMatcher] sentence-transformers not installed. "
            "Run: pip install sentence-transformers"
        )
        return

    try:
        logger.info("[SemanticMatcher] Loading all-MiniLM-L6-v2 model…")
        _model = SentenceTransformer("all-MiniLM-L6-v2")
        _category_embeddings = _model.encode(
            CATEGORY_PHRASES,
            convert_to_numpy=True,
            normalize_embeddings=True,  # unit vectors → cosine sim = dot product
            show_progress_bar=False,
        )
        logger.info(
            f"[SemanticMatcher] Model ready. "
            f"Category matrix: {_category_embeddings.shape}"
        )
    except Exception as e:
        logger.error(f"[SemanticMatcher] Failed to load model: {e}")
        _model = None
        _category_embeddings = None


def semantic_category_match(
    query_text: str,
    top_k: int = 3,
    threshold: float = 0.30,
) -> List[str]:
    """
    Return OSM category keys whose semantic embedding is closest to the query.

    Uses cosine similarity between the query embedding and pre-computed
    category phrase embeddings.  Only returns categories whose similarity
    exceeds ``threshold`` — this prevents low-confidence matches from
    polluting results for queries that genuinely have no POI intent.

    Args:
        query_text:  Raw user query string (not pre-processed).
        top_k:       Maximum number of categories to return.
        threshold:   Minimum cosine similarity to accept a match (0–1).
                     0.30 is intentionally conservative — semantic matching
                     is a fallback, so false positives are more harmful than
                     false negatives here.

    Returns:
        List of OSM category key strings, ordered by similarity descending.
        Empty list if model unavailable or no match exceeds threshold.

    Example
    -------
    >>> semantic_category_match("somewhere to grab lunch")
    ['restaurant', 'cafe', 'fast_food']

    >>> semantic_category_match("a quiet pint after the walk")
    ['bar']

    >>> semantic_category_match("walk along the canal")
    []   # no POI intent — correctly returns nothing
    """
    import numpy as np

    _load_model()

    if _model is None or _category_embeddings is None:
        return []

    try:
        query_embedding = _model.encode(
            [query_text],
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )[
            0
        ]  # shape: (embedding_dim,)

        # Cosine similarity — dot product of unit vectors
        similarities = _category_embeddings @ query_embedding  # shape: (n_categories,)

        # Sort descending and take top_k above threshold
        ranked_indices = similarities.argsort()[::-1]
        matches = []
        for idx in ranked_indices[:top_k]:
            score = float(similarities[idx])
            if score >= threshold:
                matches.append((CATEGORY_KEYS[idx], score))
            else:
                break  # sorted, so all subsequent will also be below threshold

        logger.debug(
            f"[SemanticMatcher] '{query_text}' → "
            + ", ".join(f"{k}({s:.2f})" for k, s in matches)
        )

        return [k for k, _ in matches]

    except Exception as e:
        logger.error(f"[SemanticMatcher] Inference error: {e}")
        return []


def semantic_category_match_with_scores(
    query_text: str,
    top_k: int = 5,
    threshold: float = 0.25,
) -> List[Tuple[str, float]]:
    """
    Same as semantic_category_match but returns (category, score) tuples.
    Useful for logging and evaluation — the score can be stored in the
    parsed query's confidence field.
    """
    import numpy as np

    _load_model()

    if _model is None or _category_embeddings is None:
        return []

    try:
        query_embedding = _model.encode(
            [query_text],
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )[0]

        similarities = _category_embeddings @ query_embedding
        ranked_indices = similarities.argsort()[::-1]

        return [
            (CATEGORY_KEYS[idx], round(float(similarities[idx]), 3))
            for idx in ranked_indices[:top_k]
            if float(similarities[idx]) >= threshold
        ]

    except Exception as e:
        logger.error(f"[SemanticMatcher] Inference error: {e}")
        return []


def warmup():
    """
    Pre-load the model at Django startup (call from AppConfig.ready()).
    Without this the first request to the discovery endpoint incurs the
    1-2 second model load.  Call warmup() to pay that cost at boot instead.
    """
    _load_model()
