"""
Experiment 06 — Natural Language Query Parsing
==============================================

Purpose
-------
Implements the Aim 6 parser evaluation suite:

6a. Category extraction accuracy
    A labelled 60-query test set, with 10 queries in each class:
      1. standard vocabulary
      2. colloquial UK terms
      3. misspellings
      4. negation
      5. compound phrases
      6. ambiguous / out-of-vocabulary

6b. Pipeline stage ablation
    Runs the full labelled set under three parser configurations:
      - full pipeline
      - exact-match-only
      - keyword + Levenshtein only

6c. Semantic fallback threshold sensitivity
    Runs semantic-only, no-keyword queries through
    semantic_category_match_with_scores(), sweeps thresholds from 0.15 to 0.50,
    and reports precision/recall/F1.

Design notes
------------
- This file only changes experiment code.
- Ablations are implemented by temporary monkey-patching inside this file.
- Direct parser fields (`categories`, `negated_categories`) are evaluated,
  not downstream POI search results.

Usage
-----
  docker compose -f docker-compose.dev.yml exec backend \
      python api/experiments/exp_06_parser_accuracy.py

Output
------
  api/experiments/results/exp_06_parser_accuracy.json
"""

from __future__ import annotations

import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

# ── Django bootstrap ──────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")

import django

django.setup()

# ── Project imports ───────────────────────────────────────────────────────────
import api.utils.discovery_parser as discovery_parser
from api.utils.discovery_parser import parse_discovery_query
from api.utils.category_embeddings import (
    CATEGORY_KEYS,
    semantic_category_match_with_scores,
)

# ── Output paths ──────────────────────────────────────────────────────────────

RESULTS_DIR = Path(__file__).parent / "results"
RESULTS_DIR.mkdir(exist_ok=True)
RESULT_PATH = RESULTS_DIR / "exp_06_parser_accuracy.json"

# ── Evaluation configuration ──────────────────────────────────────────────────

VARIANTS = ["full", "exact_match_only", "keyword_levenshtein_only"]

CLASS_ORDER = [
    "standard_vocabulary",
    "colloquial_uk_terms",
    "misspellings",
    "negation",
    "compound_phrases",
    "ambiguous_oov",
]

FIRST_FIVE_CLASSES = CLASS_ORDER[:5]
AMBIGUOUS_CLASS = "ambiguous_oov"

SEMANTIC_THRESHOLDS = [round(x / 100, 2) for x in range(15, 51, 5)]

# ── Labelled test set for 6a / 6b ─────────────────────────────────────────────

TEST_SET = [
    # Standard vocabulary — direct category names and obvious category labels.
    {
        "id": "std_01",
        "class": "standard_vocabulary",
        "query": "cafe near me",
        "positive_categories": ["cafe"],
        "negated_categories": [],
    },
    {
        "id": "std_02",
        "class": "standard_vocabulary",
        "query": "museum nearby",
        "positive_categories": ["museum"],
        "negated_categories": [],
    },
    {
        "id": "std_03",
        "class": "standard_vocabulary",
        "query": "park within 2 km",
        "positive_categories": ["park"],
        "negated_categories": [],
    },
    {
        "id": "std_04",
        "class": "standard_vocabulary",
        "query": "quiet library within 1 km",
        "positive_categories": ["library"],
        "negated_categories": [],
    },
    {
        "id": "std_05",
        "class": "standard_vocabulary",
        "query": "restaurant nearby",
        "positive_categories": ["restaurant"],
        "negated_categories": [],
    },
    {
        "id": "std_06",
        "class": "standard_vocabulary",
        "query": "bar nearby",
        "positive_categories": ["bar"],
        "negated_categories": [],
    },
    {
        "id": "std_07",
        "class": "standard_vocabulary",
        "query": "gym nearby",
        "positive_categories": ["gym"],
        "negated_categories": [],
    },
    {
        "id": "std_08",
        "class": "standard_vocabulary",
        "query": "shopping nearby",
        "positive_categories": ["shopping"],
        "negated_categories": [],
    },
    {
        "id": "std_09",
        "class": "standard_vocabulary",
        "query": "entertainment nearby",
        "positive_categories": ["entertainment"],
        "negated_categories": [],
    },
    {
        "id": "std_10",
        "class": "standard_vocabulary",
        "query": "pharmacy near me",
        "positive_categories": ["pharmacy"],
        "negated_categories": [],
        "note": "Tests a direct category present in semantic labels but not the keyword ontology.",
    },
    # Colloquial UK terms — distinctive ontology synonyms.
    {
        "id": "uk_01",
        "class": "colloquial_uk_terms",
        "query": "a caff near me",
        "positive_categories": ["cafe"],
        "negated_categories": [],
    },
    {
        "id": "uk_02",
        "class": "colloquial_uk_terms",
        "query": "boozer nearby",
        "positive_categories": ["bar"],
        "negated_categories": [],
    },
    {
        "id": "uk_03",
        "class": "colloquial_uk_terms",
        "query": "best chippy nearby",
        "positive_categories": ["restaurant"],
        "negated_categories": [],
    },
    {
        "id": "uk_04",
        "class": "colloquial_uk_terms",
        "query": "greasy spoon for breakfast",
        "positive_categories": ["cafe"],
        "negated_categories": [],
    },
    {
        "id": "uk_05",
        "class": "colloquial_uk_terms",
        "query": "leisure centre nearby",
        "positive_categories": ["gym"],
        "negated_categories": [],
    },
    {
        "id": "uk_06",
        "class": "colloquial_uk_terms",
        "query": "somewhere for a pint",
        "positive_categories": ["bar"],
        "negated_categories": [],
    },
    {
        "id": "uk_07",
        "class": "colloquial_uk_terms",
        "query": "high street shops nearby",
        "positive_categories": ["shopping"],
        "negated_categories": [],
    },
    {
        "id": "uk_08",
        "class": "colloquial_uk_terms",
        "query": "walk by the heath",
        "positive_categories": ["park"],
        "negated_categories": [],
    },
    {
        "id": "uk_09",
        "class": "colloquial_uk_terms",
        "query": "ale house nearby",
        "positive_categories": ["bar"],
        "negated_categories": [],
    },
    {
        "id": "uk_10",
        "class": "colloquial_uk_terms",
        "query": "bookshop nearby",
        "positive_categories": ["library"],
        "negated_categories": [],
    },
    # Misspellings — includes edit-distance <= 2 positives and > 2 negatives.
    {
        "id": "mis_01",
        "class": "misspellings",
        "query": "resturant nearby",
        "positive_categories": ["restaurant"],
        "negated_categories": [],
        "edit_distance_expectation": "<=2_should_match",
    },
    {
        "id": "mis_02",
        "class": "misspellings",
        "query": "libary to study in",
        "positive_categories": ["library"],
        "negated_categories": [],
        "edit_distance_expectation": "<=2_should_match",
    },
    {
        "id": "mis_03",
        "class": "misspellings",
        "query": "museam open today",
        "positive_categories": ["museum"],
        "negated_categories": [],
        "edit_distance_expectation": "<=2_should_match",
    },
    {
        "id": "mis_04",
        "class": "misspellings",
        "query": "pharmcy nearby",
        "positive_categories": ["pharmacy"],
        "negated_categories": [],
        "edit_distance_expectation": "<=2_should_match_if_target_exists",
    },
    {
        "id": "mis_05",
        "class": "misspellings",
        "query": "gymnasuim nearby",
        "positive_categories": [],
        "negated_categories": [],
        "edit_distance_expectation": ">2_should_not_fuzzy_match",
    },
    {
        "id": "mis_06",
        "class": "misspellings",
        "query": "cafee near me",
        "positive_categories": ["cafe"],
        "negated_categories": [],
        "edit_distance_expectation": "<=2_should_match",
    },
    {
        "id": "mis_07",
        "class": "misspellings",
        "query": "shoppng centre nearby",
        "positive_categories": ["shopping"],
        "negated_categories": [],
        "edit_distance_expectation": "<=2_should_match",
    },
    {
        "id": "mis_08",
        "class": "misspellings",
        "query": "cinma nearby",
        "positive_categories": ["entertainment"],
        "negated_categories": [],
        "edit_distance_expectation": "<=2_should_match",
    },
    {
        "id": "mis_09",
        "class": "misspellings",
        "query": "rezztauront nearby",
        "positive_categories": [],
        "negated_categories": [],
        "edit_distance_expectation": ">2_should_not_fuzzy_match",
    },
    {
        "id": "mis_10",
        "class": "misspellings",
        "query": "parrk nearby",
        "positive_categories": ["park"],
        "negated_categories": [],
        "edit_distance_expectation": "<=2_should_match",
    },
    # Negation — categories, attributes, hard cases, and span boundary.
    {
        "id": "neg_01",
        "class": "negation",
        "query": "cafe but not bar",
        "positive_categories": ["cafe"],
        "negated_categories": ["bar"],
    },
    {
        "id": "neg_02",
        "class": "negation",
        "query": "restaurant without pub",
        "positive_categories": ["restaurant"],
        "negated_categories": ["bar"],
    },
    {
        "id": "neg_03",
        "class": "negation",
        "query": "park with no cafe",
        "positive_categories": ["park"],
        "negated_categories": ["cafe"],
    },
    {
        "id": "neg_04",
        "class": "negation",
        "query": "walk to a cafe, avoiding pubs",
        "positive_categories": ["cafe"],
        "negated_categories": ["bar"],
    },
    {
        "id": "neg_05",
        "class": "negation",
        "query": "not somewhere without outdoor seating",
        "positive_categories": [],
        "negated_categories": [],
        "expected_attributes": ["outdoor"],
        "expected_negated_attributes": [],
        "note": "Double negation: correct interpretation is positive outdoor seating; fixed-span negation is expected to struggle.",
    },
    {
        "id": "neg_06",
        "class": "negation",
        "query": "restaurant with no wifi",
        "positive_categories": ["restaurant"],
        "negated_categories": [],
        "expected_negated_attributes": ["wifi"],
    },
    {
        "id": "neg_07",
        "class": "negation",
        "query": "museum avoid cafe",
        "positive_categories": ["museum"],
        "negated_categories": ["cafe"],
    },
    {
        "id": "neg_08",
        "class": "negation",
        "query": "bar but no restaurant",
        "positive_categories": ["bar"],
        "negated_categories": ["restaurant"],
    },
    {
        "id": "neg_09",
        "class": "negation",
        "query": "library not gym",
        "positive_categories": ["library"],
        "negated_categories": ["gym"],
    },
    {
        "id": "neg_10",
        "class": "negation",
        "query": "cafe without very loud crowded busy pubs nearby",
        "positive_categories": ["cafe"],
        "negated_categories": ["bar"],
        "note": "User intent is to avoid pubs, but 'pubs' is five tokens after 'without', beyond NEGATION_SPAN=4; fixed-span negation is expected to fail.",
    },
    # Compound phrases — longest-first and overlap with downstream keyword passes.
    {
        "id": "cmp_01",
        "class": "compound_phrases",
        "query": "beer garden near me",
        "positive_categories": ["bar"],
        "negated_categories": [],
    },
    {
        "id": "cmp_02",
        "class": "compound_phrases",
        "query": "coffee shop nearby",
        "positive_categories": ["cafe"],
        "negated_categories": [],
    },
    {
        "id": "cmp_03",
        "class": "compound_phrases",
        "query": "nature reserve nearby",
        "positive_categories": ["park"],
        "negated_categories": [],
    },
    {
        "id": "cmp_04",
        "class": "compound_phrases",
        "query": "art gallery nearby",
        "positive_categories": ["museum"],
        "negated_categories": [],
    },
    {
        "id": "cmp_05",
        "class": "compound_phrases",
        "query": "fish and chips nearby",
        "positive_categories": ["restaurant"],
        "negated_categories": [],
        "note": "Expected to expose whether the compound table covers this common UK food phrase.",
    },
    {
        "id": "cmp_06",
        "class": "compound_phrases",
        "query": "sports bar nearby",
        "positive_categories": ["bar"],
        "negated_categories": [],
    },
    {
        "id": "cmp_07",
        "class": "compound_phrases",
        "query": "coffee shop near a park",
        "positive_categories": ["cafe", "park"],
        "negated_categories": [],
    },
    {
        "id": "cmp_08",
        "class": "compound_phrases",
        "query": "dog friendly pub",
        "positive_categories": ["bar"],
        "negated_categories": [],
    },
    {
        "id": "cmp_09",
        "class": "compound_phrases",
        "query": "places to eat near me",
        "positive_categories": ["restaurant", "cafe"],
        "negated_categories": [],
    },
    {
        "id": "cmp_10",
        "class": "compound_phrases",
        "query": "open mic nearby",
        "positive_categories": ["bar"],
        "negated_categories": [],
    },
    # Ambiguous / out-of-vocabulary — boundary of parser intent.
    {
        "id": "amb_01",
        "class": "ambiguous_oov",
        "query": "somewhere relaxing",
        "positive_categories": [],
        "negated_categories": [],
        "semantic_reasonable_categories": ["park", "library", "cafe"],
        "is_no_category_boundary_case": True,
    },
    {
        "id": "amb_02",
        "class": "ambiguous_oov",
        "query": "nice walk please",
        "positive_categories": [],
        "negated_categories": [],
        "semantic_reasonable_categories": [],
        "is_no_category_boundary_case": True,
    },
    {
        "id": "amb_03",
        "class": "ambiguous_oov",
        "query": "just want to explore",
        "positive_categories": [],
        "negated_categories": [],
        "semantic_reasonable_categories": [],
        "is_no_category_boundary_case": True,
    },
    {
        "id": "amb_04",
        "class": "ambiguous_oov",
        "query": "good vibes",
        "positive_categories": [],
        "negated_categories": [],
        "semantic_reasonable_categories": [],
        "is_no_category_boundary_case": True,
    },
    {
        "id": "amb_05",
        "class": "ambiguous_oov",
        "query": "somewhere instagrammable",
        "positive_categories": [],
        "negated_categories": [],
        "semantic_reasonable_categories": ["viewpoint", "museum", "park"],
        "is_no_category_boundary_case": True,
    },
    {
        "id": "amb_06",
        "class": "ambiguous_oov",
        "query": "hidden gem near me",
        "positive_categories": [],
        "negated_categories": [],
        "semantic_reasonable_categories": [],
        "is_no_category_boundary_case": True,
    },
    {
        "id": "amb_07",
        "class": "ambiguous_oov",
        "query": "record shop",
        "positive_categories": ["shopping"],
        "negated_categories": [],
        "semantic_reasonable_categories": ["shopping", "entertainment"],
        "is_no_category_boundary_case": False,
    },
    {
        "id": "amb_08",
        "class": "ambiguous_oov",
        "query": "vintage store",
        "positive_categories": ["shopping"],
        "negated_categories": [],
        "semantic_reasonable_categories": ["shopping"],
        "is_no_category_boundary_case": False,
    },
    {
        "id": "amb_09",
        "class": "ambiguous_oov",
        "query": "climbing wall",
        "positive_categories": ["gym"],
        "negated_categories": [],
        "semantic_reasonable_categories": ["gym", "sports"],
        "is_no_category_boundary_case": False,
    },
    {
        "id": "amb_10",
        "class": "ambiguous_oov",
        "query": "somewhere to grab lunch",
        "positive_categories": ["restaurant", "cafe"],
        "negated_categories": [],
        "semantic_reasonable_categories": ["restaurant", "cafe", "fast_food"],
        "is_no_category_boundary_case": False,
    },
]

# ── Semantic threshold set for 6c ─────────────────────────────────────────────

SEMANTIC_THRESHOLD_TEST_SET = [
    {
        "id": "sem_01",
        "query": "somewhere relaxing",
        "gold_categories": [],
        "reasonable_categories": ["park", "library", "cafe"],
    },
    {"id": "sem_02", "query": "nice walk please", "gold_categories": []},
    {"id": "sem_03", "query": "just want to explore", "gold_categories": []},
    {"id": "sem_04", "query": "good vibes", "gold_categories": []},
    {
        "id": "sem_05",
        "query": "somewhere instagrammable",
        "gold_categories": [],
        "reasonable_categories": ["viewpoint", "museum", "park"],
    },
    {"id": "sem_06", "query": "hidden gem near me", "gold_categories": []},
    {
        "id": "sem_07",
        "query": "record shop",
        "gold_categories": ["shopping"],
    },
    {
        "id": "sem_08",
        "query": "vintage store",
        "gold_categories": ["shopping"],
    },
    {
        "id": "sem_09",
        "query": "climbing wall",
        "gold_categories": ["gym", "sports"],
    },
    {
        "id": "sem_10",
        "query": "somewhere to grab lunch",
        "gold_categories": ["restaurant", "cafe", "fast_food"],
    },
    {
        "id": "sem_11",
        "query": "quiet place to read",
        "gold_categories": ["library", "cafe", "park"],
    },
    {
        "id": "sem_12",
        "query": "place for a quick bite",
        "gold_categories": ["fast_food", "restaurant", "cafe"],
    },
    {
        "id": "sem_13",
        "query": "somewhere to buy groceries",
        "gold_categories": ["supermarket", "shopping"],
    },
    {
        "id": "sem_14",
        "query": "cash machine nearby",
        "gold_categories": ["atm"],
    },
    {
        "id": "sem_15",
        "query": "medicine shop",
        "gold_categories": ["pharmacy"],
    },
    {
        "id": "sem_16",
        "query": "place to stay overnight",
        "gold_categories": ["hotel"],
    },
    {
        "id": "sem_17",
        "query": "somewhere with a scenic view",
        "gold_categories": ["viewpoint", "park"],
    },
    {
        "id": "sem_18",
        "query": "walk along the canal",
        "gold_categories": [],
    },
    {
        "id": "sem_19",
        "query": "family place for kids to play",
        "gold_categories": ["playground", "park"],
    },
    {
        "id": "sem_20",
        "query": "religious building nearby",
        "gold_categories": ["place_of_worship"],
    },
    {
        "id": "sem_21",
        "query": "place to watch a film",
        "gold_categories": ["entertainment"],
    },
    {
        "id": "sem_22",
        "query": "public bathroom nearby",
        "gold_categories": ["toilets"],
    },
    {
        "id": "sem_23",
        "query": "somewhere to get a haircut",
        "gold_categories": [],
    },
    {
        "id": "sem_24",
        "query": "cheap date idea",
        "gold_categories": [],
    },
]

# ── Helpers ───────────────────────────────────────────────────────────────────


def _json_safe(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if hasattr(value, "item"):
        try:
            return _json_safe(value.item())
        except Exception:
            pass
    return str(value)


def _round_or_none(value, digits=3):
    return round(value, digits) if value is not None else None


def _precision_recall_f1(tp, fp, fn):
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    if precision is None or recall is None or (precision + recall) == 0:
        f1 = None
    else:
        f1 = 2 * precision * recall / (precision + recall)
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": _round_or_none(precision),
        "recall": _round_or_none(recall),
        "f1": _round_or_none(f1),
    }


def _signed_labels(positive_categories, negated_categories):
    labels = {f"+{cat}" for cat in positive_categories}
    labels.update({f"-{cat}" for cat in negated_categories})
    return labels


def _score_label_sets(gold, pred):
    tp = len(gold & pred)
    fp = len(pred - gold)
    fn = len(gold - pred)
    return tp, fp, fn


def _exact_match(gold, pred):
    return gold == pred


def _mean_or_none(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


@contextmanager
def _parser_variant_mode(variant):
    original_fuzzy = discovery_parser._fuzzy_match
    original_semantic = discovery_parser.semantic_category_match

    if variant == "full":
        yield
        return

    if variant == "exact_match_only":
        discovery_parser._fuzzy_match = lambda *args, **kwargs: None
        discovery_parser.semantic_category_match = lambda *args, **kwargs: []
    elif variant == "keyword_levenshtein_only":
        discovery_parser.semantic_category_match = lambda *args, **kwargs: []
    else:
        raise ValueError(f"Unknown parser variant: {variant}")

    try:
        yield
    finally:
        discovery_parser._fuzzy_match = original_fuzzy
        discovery_parser.semantic_category_match = original_semantic


def _run_parser(query_text, variant):
    with _parser_variant_mode(variant):
        return parse_discovery_query(query_text)


def _evaluate_case(case, variant):
    parsed = _run_parser(case["query"], variant)

    gold_positive = set(case["positive_categories"])
    gold_negative = set(case["negated_categories"])
    gold_attributes = set(case.get("expected_attributes", []))
    gold_negated_attributes = set(case.get("expected_negated_attributes", []))
    pred_positive = set(parsed.get("categories", []))
    pred_negative = set(parsed.get("negated_categories", []))
    pred_attributes = set(parsed.get("attributes", []))
    pred_negated_attributes = set(parsed.get("negated_attributes", []))

    gold_signed = _signed_labels(gold_positive, gold_negative)
    pred_signed = _signed_labels(pred_positive, pred_negative)
    gold_signed_attributes = _signed_labels(gold_attributes, gold_negated_attributes)
    pred_signed_attributes = _signed_labels(pred_attributes, pred_negated_attributes)

    pos_tp, pos_fp, pos_fn = _score_label_sets(gold_positive, pred_positive)
    signed_tp, signed_fp, signed_fn = _score_label_sets(gold_signed, pred_signed)
    attr_tp, attr_fp, attr_fn = _score_label_sets(gold_attributes, pred_attributes)
    signed_attr_tp, signed_attr_fp, signed_attr_fn = _score_label_sets(
        gold_signed_attributes, pred_signed_attributes
    )

    no_category_boundary = bool(case.get("is_no_category_boundary_case"))
    semantic_reasonable = set(case.get("semantic_reasonable_categories", []))
    if semantic_reasonable:
        reasonable_match = bool(pred_positive & semantic_reasonable)
    else:
        reasonable_match = None

    edit_distance_expectation = case.get("edit_distance_expectation")
    fuzzy_corrections = parsed.get("fuzzy_corrections", [])
    fuzzy_rejection_correct = None
    fuzzy_acceptance_observed = None
    if edit_distance_expectation:
        if edit_distance_expectation.startswith(">2_should_not"):
            fuzzy_rejection_correct = not bool(fuzzy_corrections)
        elif edit_distance_expectation.startswith("<=2_should_match"):
            fuzzy_acceptance_observed = bool(fuzzy_corrections)

    return {
        "id": case["id"],
        "class": case["class"],
        "query": case["query"],
        "gold": {
            "positive_categories": sorted(gold_positive),
            "negated_categories": sorted(gold_negative),
            "signed_labels": sorted(gold_signed),
            "attributes": sorted(gold_attributes),
            "negated_attributes": sorted(gold_negated_attributes),
            "signed_attribute_labels": sorted(gold_signed_attributes),
        },
        "predicted": {
            "positive_categories": sorted(pred_positive),
            "negated_categories": sorted(pred_negative),
            "signed_labels": sorted(pred_signed),
            "attributes": sorted(pred_attributes),
            "negated_attributes": sorted(pred_negated_attributes),
            "signed_attribute_labels": sorted(pred_signed_attributes),
        },
        "metrics": {
            "positive": _precision_recall_f1(pos_tp, pos_fp, pos_fn),
            "signed": _precision_recall_f1(signed_tp, signed_fp, signed_fn),
            "attributes": _precision_recall_f1(attr_tp, attr_fp, attr_fn),
            "signed_attributes": _precision_recall_f1(
                signed_attr_tp, signed_attr_fp, signed_attr_fn
            ),
            "positive_exact_match": _exact_match(gold_positive, pred_positive),
            "signed_exact_match": _exact_match(gold_signed, pred_signed),
            "attribute_exact_match": _exact_match(gold_attributes, pred_attributes),
            "signed_attribute_exact_match": _exact_match(
                gold_signed_attributes, pred_signed_attributes
            ),
            "ambiguous_no_category_false_positive": (
                bool(pred_positive) if no_category_boundary else None
            ),
            "ambiguous_semantic_reasonable_match": reasonable_match,
            "edit_distance_expectation": edit_distance_expectation,
            "fuzzy_rejection_correct": fuzzy_rejection_correct,
            "fuzzy_acceptance_observed": fuzzy_acceptance_observed,
        },
        "parser_signals": {
            "semantic_fallback": bool(parsed.get("semantic_fallback")),
            "fuzzy_corrections": fuzzy_corrections,
            "compound_matches": parsed.get("compound_matches", []),
            "matched_terms": parsed.get("matched_terms", []),
            "intent": parsed.get("intent"),
            "confidence": parsed.get("confidence"),
            "attributes": parsed.get("attributes", []),
            "negated_attributes": parsed.get("negated_attributes", []),
        },
    }


def _aggregate_case_rows(rows):
    pos_tp = sum(row["metrics"]["positive"]["tp"] for row in rows)
    pos_fp = sum(row["metrics"]["positive"]["fp"] for row in rows)
    pos_fn = sum(row["metrics"]["positive"]["fn"] for row in rows)

    signed_tp = sum(row["metrics"]["signed"]["tp"] for row in rows)
    signed_fp = sum(row["metrics"]["signed"]["fp"] for row in rows)
    signed_fn = sum(row["metrics"]["signed"]["fn"] for row in rows)

    attr_tp = sum(row["metrics"]["attributes"]["tp"] for row in rows)
    attr_fp = sum(row["metrics"]["attributes"]["fp"] for row in rows)
    attr_fn = sum(row["metrics"]["attributes"]["fn"] for row in rows)

    signed_attr_tp = sum(row["metrics"]["signed_attributes"]["tp"] for row in rows)
    signed_attr_fp = sum(row["metrics"]["signed_attributes"]["fp"] for row in rows)
    signed_attr_fn = sum(row["metrics"]["signed_attributes"]["fn"] for row in rows)

    no_category_rows = [
        row
        for row in rows
        if row["metrics"]["ambiguous_no_category_false_positive"] is not None
    ]
    reasonable_rows = [
        row
        for row in rows
        if row["metrics"]["ambiguous_semantic_reasonable_match"] is not None
    ]

    return {
        "cases": len(rows),
        "positive_category_metrics": _precision_recall_f1(pos_tp, pos_fp, pos_fn),
        "signed_category_metrics": _precision_recall_f1(
            signed_tp, signed_fp, signed_fn
        ),
        "attribute_metrics": _precision_recall_f1(attr_tp, attr_fp, attr_fn),
        "signed_attribute_metrics": _precision_recall_f1(
            signed_attr_tp, signed_attr_fp, signed_attr_fn
        ),
        "positive_exact_match_rate": _round_or_none(
            sum(1 for row in rows if row["metrics"]["positive_exact_match"]) / len(rows)
            if rows
            else None
        ),
        "signed_exact_match_rate": _round_or_none(
            sum(1 for row in rows if row["metrics"]["signed_exact_match"]) / len(rows)
            if rows
            else None
        ),
        "attribute_exact_match_rate": _round_or_none(
            sum(1 for row in rows if row["metrics"]["attribute_exact_match"]) / len(rows)
            if rows
            else None
        ),
        "signed_attribute_exact_match_rate": _round_or_none(
            sum(1 for row in rows if row["metrics"]["signed_attribute_exact_match"]) / len(rows)
            if rows
            else None
        ),
        "semantic_fallback_cases": sum(
            1 for row in rows if row["parser_signals"]["semantic_fallback"]
        ),
        "semantic_fallback_trigger_rate": _round_or_none(
            sum(1 for row in rows if row["parser_signals"]["semantic_fallback"]) / len(rows)
            if rows
            else None
        ),
        "fuzzy_correction_cases": sum(
            1 for row in rows if row["parser_signals"]["fuzzy_corrections"]
        ),
        "compound_match_cases": sum(
            1 for row in rows if row["parser_signals"]["compound_matches"]
        ),
        "fuzzy_rejection_checks": sum(
            1 for row in rows if row["metrics"]["fuzzy_rejection_correct"] is not None
        ),
        "fuzzy_rejection_correct_rate": _round_or_none(
            sum(
                1
                for row in rows
                if row["metrics"]["fuzzy_rejection_correct"] is True
            )
            / sum(
                1
                for row in rows
                if row["metrics"]["fuzzy_rejection_correct"] is not None
            )
            if any(
                row["metrics"]["fuzzy_rejection_correct"] is not None
                for row in rows
            )
            else None
        ),
        "fuzzy_acceptance_observed_rate": _round_or_none(
            sum(
                1
                for row in rows
                if row["metrics"]["fuzzy_acceptance_observed"] is True
            )
            / sum(
                1
                for row in rows
                if row["metrics"]["fuzzy_acceptance_observed"] is not None
            )
            if any(
                row["metrics"]["fuzzy_acceptance_observed"] is not None
                for row in rows
            )
            else None
        ),
        "ambiguous_no_category_false_positive_rate": _round_or_none(
            sum(
                1
                for row in no_category_rows
                if row["metrics"]["ambiguous_no_category_false_positive"]
            )
            / len(no_category_rows)
            if no_category_rows
            else None
        ),
        "ambiguous_semantic_reasonable_match_rate": _round_or_none(
            sum(
                1
                for row in reasonable_rows
                if row["metrics"]["ambiguous_semantic_reasonable_match"]
            )
            / len(reasonable_rows)
            if reasonable_rows
            else None
        ),
    }


def _evaluate_variant(variant):
    rows = [_evaluate_case(case, variant) for case in TEST_SET]
    by_class = {}
    for class_name in CLASS_ORDER:
        class_rows = [row for row in rows if row["class"] == class_name]
        by_class[class_name] = _aggregate_case_rows(class_rows)

    return {
        "overall": _aggregate_case_rows(rows),
        "by_class": by_class,
        "cases": rows,
    }


def _metric_delta(new_value, old_value):
    if new_value is None or old_value is None:
        return None
    return _round_or_none(new_value - old_value)


def _build_6a_summary(full_eval):
    first_five_rows = [
        row for row in full_eval["cases"] if row["class"] in FIRST_FIVE_CLASSES
    ]
    ambiguous_rows = [
        row for row in full_eval["cases"] if row["class"] == AMBIGUOUS_CLASS
    ]
    return {
        "overall_first_five_classes": _aggregate_case_rows(first_five_rows),
        "per_class": {
            class_name: full_eval["by_class"][class_name] for class_name in CLASS_ORDER
        },
        "ambiguous_oov_boundary_metrics": _aggregate_case_rows(ambiguous_rows),
    }


def _build_6b_ablation_summary(variant_evals):
    table = {}
    delta_from_exact = {}
    delta_full_minus_keyword_levenshtein = {}

    for class_name in CLASS_ORDER:
        table[class_name] = {}
        for variant in VARIANTS:
            table[class_name][variant] = variant_evals[variant]["by_class"][class_name][
                "positive_category_metrics"
            ]["f1"]

        delta_from_exact[class_name] = _metric_delta(
            table[class_name]["full"],
            table[class_name]["exact_match_only"],
        )
        delta_full_minus_keyword_levenshtein[class_name] = _metric_delta(
            table[class_name]["full"],
            table[class_name]["keyword_levenshtein_only"],
        )

    overall = {}
    for variant in VARIANTS:
        overall[variant] = variant_evals[variant]["overall"][
            "positive_category_metrics"
        ]["f1"]

    return {
        "f1_table_by_class": table,
        "overall_f1_by_variant": overall,
        "delta_f1_full_minus_exact_match_only": delta_from_exact,
        "delta_f1_full_minus_keyword_levenshtein_only": (
            delta_full_minus_keyword_levenshtein
        ),
        "suggested_bar_chart": {
            "x": CLASS_ORDER,
            "y": [delta_from_exact[class_name] for class_name in CLASS_ORDER],
            "label": "F1 delta: full pipeline minus exact-match-only",
        },
    }


def _semantic_scores_for_query(query):
    return semantic_category_match_with_scores(query, top_k=3, threshold=0.0)


def _threshold_predictions(score_rows, threshold):
    predictions = {}
    for row in score_rows:
        predictions[row["id"]] = {
            cat for cat, score in row["top3_scores"] if score >= threshold
        }
    return predictions


def _evaluate_threshold(score_rows, threshold):
    predictions = _threshold_predictions(score_rows, threshold)
    tp = fp = fn = 0
    no_category_cases = 0
    no_category_false_positives = 0

    for row in score_rows:
        gold = set(row["gold_categories"])
        pred = predictions[row["id"]]
        a, b, c = _score_label_sets(gold, pred)
        tp += a
        fp += b
        fn += c
        if not gold:
            no_category_cases += 1
            if pred:
                no_category_false_positives += 1

    metrics = _precision_recall_f1(tp, fp, fn)
    metrics["threshold"] = threshold
    metrics["no_category_false_positive_rate"] = _round_or_none(
        no_category_false_positives / no_category_cases
        if no_category_cases
        else None
    )
    return metrics


def _run_6c_threshold_sensitivity():
    score_rows = []
    for case in SEMANTIC_THRESHOLD_TEST_SET:
        scores = _semantic_scores_for_query(case["query"])
        score_rows.append(
            {
                "id": case["id"],
                "query": case["query"],
                "gold_categories": case["gold_categories"],
                "reasonable_categories": case.get("reasonable_categories", []),
                "top3_scores": scores,
            }
        )

    threshold_rows = [
        _evaluate_threshold(score_rows, threshold) for threshold in SEMANTIC_THRESHOLDS
    ]
    best = max(
        threshold_rows,
        key=lambda row: row["f1"] if row["f1"] is not None else -1,
    )

    return {
        "thresholds": SEMANTIC_THRESHOLDS,
        "evaluation_note": (
            "sem_01-sem_10 intentionally overlap with the 6a ambiguous/OOV class, "
            "but are evaluated here against raw semantic similarity scores rather "
            "than the full parser pipeline. sem_11-sem_24 add extra semantic-only "
            "coverage for threshold calibration."
        ),
        "threshold_sweep": threshold_rows,
        "best_threshold_by_f1": best,
        "score_examples": score_rows,
        "precision_recall_curve": {
            "x_recall": [row["recall"] for row in threshold_rows],
            "y_precision": [row["precision"] for row in threshold_rows],
            "threshold_labels": [row["threshold"] for row in threshold_rows],
        },
    }


def _sanity_check_test_set():
    counts = {class_name: 0 for class_name in CLASS_ORDER}
    for case in TEST_SET:
        counts[case["class"]] += 1
    return {
        "class_counts": counts,
        "expected_count_per_class": 10,
        "total_cases": len(TEST_SET),
        "passes": len(TEST_SET) >= 60 and all(v >= 10 for v in counts.values()),
    }


# ── Main entrypoint ───────────────────────────────────────────────────────────


def run():
    t0 = time.time()
    print("=" * 72)
    print("Experiment 06 — Natural Language Query Parsing")
    print("=" * 72)
    print(f"Evaluating {len(TEST_SET)} labelled queries across {len(CLASS_ORDER)} classes")

    variant_evals = {}
    for variant in VARIANTS:
        print(f"  Running variant: {variant}")
        variant_evals[variant] = _evaluate_variant(variant)

    print("  Running semantic threshold sensitivity sweep")
    threshold_eval = _run_6c_threshold_sensitivity()

    out = {
        "meta": {
            "generated_at_epoch_s": round(time.time(), 3),
            "duration_s": round(time.time() - t0, 2),
            "result_path": RESULT_PATH,
            "class_order": CLASS_ORDER,
            "variants": VARIANTS,
            "num_labelled_cases": len(TEST_SET),
            "test_set_sanity": _sanity_check_test_set(),
            "evaluation_note": (
                "6a/6b evaluate direct parser fields `categories` and "
                "`negated_categories`; 6c evaluates semantic matcher scores directly."
            ),
            "semantic_corpus_note": (
                "The 6c gold labels were checked against CATEGORY_KEYS; labels such "
                "as fast_food, supermarket, atm, hotel, playground, sports, "
                "place_of_worship, and toilets are semantic-corpus labels even when "
                "they are not direct discovery-parser ontology categories."
            ),
            "semantic_category_keys": CATEGORY_KEYS,
        },
        "experiment_6a_category_extraction_accuracy": _build_6a_summary(
            variant_evals["full"]
        ),
        "experiment_6b_pipeline_stage_ablation": _build_6b_ablation_summary(
            variant_evals
        ),
        "experiment_6c_semantic_threshold_sensitivity": threshold_eval,
        "variants": variant_evals,
        "labelled_test_set": TEST_SET,
        "semantic_threshold_test_set": SEMANTIC_THRESHOLD_TEST_SET,
    }

    RESULT_PATH.write_text(json.dumps(_json_safe(out), indent=2))
    print(f"Saved results to {RESULT_PATH}")


if __name__ == "__main__":
    run()
