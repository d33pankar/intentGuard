"""The `tfidf` family (ADR-0030): numbers in JSON scored in plain Python, as
scikit-learn scores them, and a score that is the expected interest
`p(INTERESTED) + 0.5 * p(UNCERTAIN)`. The file is checked field by field: nothing but
three finite probabilities can come out of it."""

from __future__ import annotations

import json
import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from intentguard.cli.demo import candidate as demo
from intentguard.domain.decisions import PolicyParams, label_for_score
from intentguard.scoring import tfidf
from intentguard.scoring.bundles import BundleError
from intentguard.scoring.pipeline import assess, prepare

TEXTS = [
    "Yes, I'm interested, please send me the details",
    "No thanks, not interested at all",
    "Maybe later, I need to think about it",
    "Call me back next week about the upgrade",
    "",
]


def _document(**overrides: object) -> dict[str, object]:
    document: dict[str, object] = json.loads(demo.members()["tfidf.json"])
    document.update(overrides)
    return document


def _parsed(**overrides: object) -> tfidf.TfidfModel:
    return tfidf.parse(json.dumps(_document(**overrides)).encode())


def test_the_score_is_the_expected_interest() -> None:
    assert tfidf.expected_interest({"INTERESTED": 1.0, "UNCERTAIN": 0.0, "DISENGAGED": 0.0}) == 1.0
    assert tfidf.expected_interest({"INTERESTED": 0.0, "UNCERTAIN": 1.0, "DISENGAGED": 0.0}) == 0.5
    assert tfidf.expected_interest({"INTERESTED": 0.0, "UNCERTAIN": 0.0, "DISENGAGED": 1.0}) == 0.0
    assert tfidf.expected_interest(
        {"INTERESTED": 0.2, "UNCERTAIN": 0.4, "DISENGAGED": 0.4}
    ) == pytest.approx(0.4)


def test_the_policy_band_makes_the_label_not_the_scorer() -> None:
    """ADR-0012: the scorer gives a score and its evidence parts; the band labels it."""
    scorer = tfidf.TfidfScorer(name="m", version="v", read=lambda: demo.members()["tfidf.json"])
    text = "Agent: Hello. Customer: Yes, please send me the details, I'm interested."
    result = assess(prepare(text), scorer, PolicyParams())
    assert result.label == label_for_score(result.score, PolicyParams())
    assert result.model_name == "m" and result.model_version == "v"


def test_scores_are_probabilities_and_the_verdict_quotes_no_text() -> None:
    scorer = tfidf.TfidfScorer(name="m", version="v", read=lambda: demo.members()["tfidf.json"])
    for text in TEXTS:
        result = scorer.score(text)
        assert 0.0 <= result.score <= 1.0
        assert sum(result.details.values()) == pytest.approx(1.0)
        assert result.score == pytest.approx(
            result.details["p_interested"] + 0.5 * result.details["p_uncertain"]
        )
        assert not text or text not in result.verdict


def test_the_file_is_read_once_when_the_scorer_loads() -> None:
    reads: list[int] = []

    def read() -> bytes:
        reads.append(1)
        return demo.members()["tfidf.json"]

    scorer = tfidf.TfidfScorer(name="m", version="v", read=read)
    scorer.score("hello there")
    scorer.score("hello again")
    assert reads == [1]


def test_plain_python_scores_as_scikit_learn_does() -> None:
    """The same weights in scikit-learn's vectorizer and classifier give the same
    probabilities (the API never imports scikit-learn; tests may)."""
    import numpy as np
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression

    corpus = [
        ("yes please send the brochure and details", "INTERESTED"),
        ("sounds great sign me up today", "INTERESTED"),
        ("not interested stop calling me", "DISENGAGED"),
        ("no thanks remove me from the list", "DISENGAGED"),
        ("maybe later I will think about it", "UNCERTAIN"),
        ("not sure call me next month perhaps", "UNCERTAIN"),
    ]
    for ngrams, sublinear in (((1, 1), False), ((1, 2), True), ((2, 3), True)):
        vectorizer = TfidfVectorizer(
            token_pattern=tfidf.WORD_PATTERN, ngram_range=ngrams, sublinear_tf=sublinear
        )
        matrix = vectorizer.fit_transform([text for text, _ in corpus])
        classifier = LogisticRegression(C=2.0, max_iter=1000).fit(matrix, [y for _, y in corpus])
        document = tfidf.document_of(
            labels=list(classifier.classes_),
            terms=list(vectorizer.get_feature_names_out()),
            idf=[float(v) for v in vectorizer.idf_],
            coef=[[float(v) for v in row] for row in classifier.coef_],
            intercept=[float(v) for v in classifier.intercept_],
            lowercase=True,
            ngram_range=ngrams,
            sublinear_tf=sublinear,
            norm="l2",
        )
        model = tfidf.parse(json.dumps(document).encode())
        for text in [*TEXTS, "Yes YES yes, send send it", "brochure brochure details today"]:
            expected = classifier.predict_proba(vectorizer.transform([text]))[0]
            found = model.probabilities(text)
            got = np.array([found[label] for label in classifier.classes_])
            assert np.allclose(got, expected, atol=1e-12), (ngrams, text)


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"format": "intentguard.tfidf/0"}, "not a intentguard.tfidf/1"),
        ({"labels": ["INTERESTED", "UNCERTAIN"]}, "labels are"),
        ({"labels": ["INTERESTED", "INTERESTED", "DISENGAGED"]}, "labels are"),
        ({"labels": [1, 2, 3]}, "labels are"),
        ({"labels": [["INTERESTED"], ["UNCERTAIN"], ["DISENGAGED"]]}, "more arrays"),
        ({"intercept": [0.0, 10**400, 0.0]}, "finite numbers only"),
        ({"intercept": [0.0, 2e6, 0.0]}, "at most 1e"),
        ({"terms": []}, "terms is a list"),
        ({"terms": ["ab", "ab"]}, "terms repeat"),
        ({"terms": [7]}, "a term is a text"),
        ({"terms": ["x" * 65]}, "a term is a text of 1 to 64"),
        ({"terms": ["a"]}, "a term is one of the words"),
        ({"terms": ["two  spaces"]}, "a term is one of the words"),
        ({"terms": ["call me", "back"]}, "a term is one of the words"),  # ngram_range [1, 1]
        ({"terms": ["no,comma"]}, "a term is one of the words"),
        ({"idf": [1.0]}, "idf holds"),
        ({"intercept": [0.0, "x", 0.0]}, "numbers only"),
        ({"intercept": [0.0, True, 0.0]}, "numbers only"),
        ({"coef": [[0.0]]}, "coef holds one row per label"),
        ({"ngram_range": [0, 1]}, "ngram_range"),
        ({"ngram_range": [1, 4]}, "ngram_range"),
        ({"norm": "l1"}, "norm"),
        ({"lowercase": 1}, "lowercase"),
        ({"pickle": "x"}, "holds exactly the keys"),
    ],
)
def test_a_bad_file_is_refused(overrides: dict[str, object], match: str) -> None:
    with pytest.raises(BundleError, match=match):
        _parsed(**overrides)


def test_non_finite_and_non_positive_numbers_are_refused() -> None:
    width = len(_document()["terms"])  # type: ignore[arg-type]
    with pytest.raises(BundleError, match="positive"):
        _parsed(idf=[0.0] * width)
    compact = json.dumps(_document(intercept=[0.0, 0.0]), separators=(",", ":"))
    text = compact.replace('"intercept":[', '"intercept":[NaN,', 1)
    assert text != compact
    with pytest.raises(BundleError, match="holds no NaN"):
        tfidf.parse(text.encode())


@settings(max_examples=60, deadline=None)
@given(st.text(max_size=300))
def test_any_text_scores_in_the_unit_interval(text: str) -> None:
    scorer = tfidf.TfidfScorer(name="m", version="v", read=lambda: demo.members()["tfidf.json"])
    score = scorer.score(text).score
    assert 0.0 <= score <= 1.0 and math.isfinite(score)
