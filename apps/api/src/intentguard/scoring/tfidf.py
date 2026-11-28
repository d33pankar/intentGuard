"""The `tfidf` model family (ADR-0030): TF-IDF features and a logistic regression over
the three labels, stored as numbers in JSON (`tfidf.json`) and scored in plain Python.

No scikit-learn at scoring time and no pickle, ever: the bundle holds numbers and
words, so loading it runs no code. The features follow scikit-learn's
`TfidfVectorizer` with the settings the file records (its token pattern, word
n-grams, raw or sublinear term counts, the stored idf, L2 normalisation), and the
probabilities its multinomial `LogisticRegression` (a softmax of the linear scores),
so a model trained offline with scikit-learn scores here as it did there; a unit test
compares the two.

A three-label model's score is its expected interest, `p(INTERESTED) + 0.5 *
p(UNCERTAIN)`, in [0, 1]. The campaign's policy band still makes the label (ADR-0012).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from intentguard.domain.labels import Label
from intentguard.domain.text import collapse_whitespace
from intentguard.scoring.bundles import BundleError, load_json
from intentguard.scoring.protocol import NonFiniteScoreError, ScoreResult

FAMILY = "tfidf"
KIND = "linear"
MEMBER = "tfidf.json"
FORMAT = "intentguard.tfidf/1"
# scikit-learn's default token pattern: words of two or more word characters.
WORD_PATTERN = r"(?u)\b\w\w+\b"
MAX_FEATURES = 200_000
MAX_TERM_CHARS = 64
MAX_NGRAM = 3
MAX_MAGNITUDE = 1e6  # any weight or idf past it is refused: the sums stay finite
LABELS = frozenset({Label.INTERESTED.value, Label.UNCERTAIN.value, Label.DISENGAGED.value})
UNCERTAIN_WEIGHT = 0.5  # an UNCERTAIN reading is half an interested one
_KEYS = frozenset(
    {
        "format",
        "labels",
        "terms",
        "idf",
        "coef",
        "intercept",
        "lowercase",
        "ngram_range",
        "sublinear_tf",
        "norm",
    }
)
_WORDS = re.compile(WORD_PATTERN)
# A term is what the features can produce: one to MAX_NGRAM words of the token pattern,
# joined by single spaces. No bracket, brace or comma can sit in one.
_TERM = re.compile(r"(?u)\w\w+(?: \w\w+)*")
# The most `[`, `{` and `,` a valid file holds, counted on its bytes before it is parsed,
# so a small file cannot inflate into millions of objects: the arrays of labels, terms,
# idf, coef and its three rows, intercept and ngram_range; the one object; and five
# commas per feature (terms, idf, three coef rows) with those between the fixed fields.
MAX_BRACKETS = 9
MAX_BRACES = 1
MAX_COMMAS = 5 * MAX_FEATURES + 16


def prepare(text: str) -> str:
    """What the model reads of a transcript, in training and in scoring alike."""
    return collapse_whitespace(text)


@dataclass(frozen=True, slots=True)
class TfidfModel:
    labels: tuple[str, ...]
    terms: Mapping[str, int]  # term -> feature index
    idf: tuple[float, ...]
    coef: tuple[tuple[float, ...], ...]  # one row per label
    intercept: tuple[float, ...]
    lowercase: bool
    ngram_range: tuple[int, int]
    sublinear_tf: bool
    norm: str | None

    def features(self, text: str) -> dict[int, float]:
        """The document's TF-IDF vector, sparse: feature index -> weight."""
        document = text.lower() if self.lowercase else text
        tokens = _WORDS.findall(document)
        low, high = self.ngram_range
        counts: dict[int, int] = {}
        for n in range(low, high + 1):
            for start in range(len(tokens) - n + 1):
                gram = tokens[start] if n == 1 else " ".join(tokens[start : start + n])
                index = self.terms.get(gram)
                if index is not None:
                    counts[index] = counts.get(index, 0) + 1
        weights = {
            index: (1.0 + math.log(count) if self.sublinear_tf else float(count)) * self.idf[index]
            for index, count in counts.items()
        }
        if self.norm == "l2":
            length = math.sqrt(sum(weight * weight for weight in weights.values()))
            if length > 0:
                weights = {index: weight / length for index, weight in weights.items()}
        return weights

    def probabilities(self, text: str) -> dict[str, float]:
        """Each label's probability: a softmax of the linear scores."""
        features = self.features(text)
        scores = [
            intercept + sum(row[index] * weight for index, weight in features.items())
            for row, intercept in zip(self.coef, self.intercept, strict=True)
        ]
        top = max(scores)
        exps = [math.exp(score - top) for score in scores]
        total = sum(exps)
        return {label: value / total for label, value in zip(self.labels, exps, strict=True)}


def expected_interest(probabilities: Mapping[str, float]) -> float:
    score = (
        probabilities[Label.INTERESTED.value]
        + UNCERTAIN_WEIGHT * probabilities[Label.UNCERTAIN.value]
    )
    return min(max(score, 0.0), 1.0)


def _fail(problem: str) -> BundleError:
    return BundleError(f"{MEMBER}: {problem}")


def _numbers(value: object, length: int, what: str) -> tuple[float, ...]:
    if not isinstance(value, list) or len(value) != length:
        raise _fail(f"{what} holds {length} numbers")
    numbers: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise _fail(f"{what} holds numbers only")
        try:
            number = float(item)
        except OverflowError:  # an integer of hundreds of digits
            raise _fail(f"{what} holds finite numbers only") from None
        if not math.isfinite(number) or abs(number) > MAX_MAGNITUDE:
            raise _fail(f"{what} holds finite numbers only, at most {MAX_MAGNITUDE:g} across")
        numbers.append(number)
    return tuple(numbers)


def _terms(value: object, ngram_range: tuple[int, int]) -> dict[str, int]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_FEATURES:
        raise _fail(f"terms is a list of 1 to {MAX_FEATURES} terms")
    low, high = ngram_range
    terms: dict[str, int] = {}
    for index, term in enumerate(value):
        if not isinstance(term, str) or not 1 <= len(term) <= MAX_TERM_CHARS:
            raise _fail(f"a term is a text of 1 to {MAX_TERM_CHARS} characters")
        if not _TERM.fullmatch(term) or not low <= term.count(" ") + 1 <= high:
            raise _fail("a term is one of the words or word n-grams the features can hold")
        if term in terms:
            raise _fail("terms repeat a term")
        terms[term] = index
    return terms


def _check_shape(data: bytes) -> None:
    """Refuse, before parsing, a file with more arrays, objects or values than a model
    can hold: parsed, `[],` repeated would be millions of lists."""
    if (
        data.count(b"[") > MAX_BRACKETS
        or data.count(b"{") > MAX_BRACES
        or data.count(b",") > MAX_COMMAS
    ):
        raise _fail("holds more arrays, objects or values than a model can")


def _settings(document: Mapping[str, object]) -> tuple[bool, tuple[int, int], bool, str | None]:
    lowercase, sublinear, norm = (
        document.get("lowercase"),
        document.get("sublinear_tf"),
        document.get("norm"),
    )
    if not isinstance(lowercase, bool) or not isinstance(sublinear, bool):
        raise _fail("lowercase and sublinear_tf are true or false")
    if norm not in ("l2", None):
        raise _fail('norm is "l2" or null')
    ngrams = document.get("ngram_range")
    if (
        not isinstance(ngrams, list)
        or len(ngrams) != 2
        or not all(isinstance(n, int) and not isinstance(n, bool) for n in ngrams)
        or not 1 <= ngrams[0] <= ngrams[1] <= MAX_NGRAM
    ):
        raise _fail(f"ngram_range is [low, high] with 1 <= low <= high <= {MAX_NGRAM}")
    return lowercase, (ngrams[0], ngrams[1]), sublinear, norm


def parse(data: bytes) -> TfidfModel:
    """The model in `tfidf.json`, every field checked: a file that would score anything
    but three finite probabilities is refused."""
    _check_shape(data)
    document = load_json(data, member=MEMBER)
    if not isinstance(document, dict):
        raise _fail("not a JSON object")
    if set(document) != _KEYS:
        raise _fail(f"holds exactly the keys {', '.join(sorted(_KEYS))}")
    if document["format"] != FORMAT:
        raise _fail(f"not a {FORMAT} model")
    labels = document["labels"]
    if (
        not isinstance(labels, list)
        or not all(isinstance(label, str) for label in labels)
        or len(labels) != len(LABELS)
        or set(labels) != LABELS
    ):
        raise _fail("labels are INTERESTED, UNCERTAIN and DISENGAGED, once each")
    lowercase, ngrams, sublinear, norm = _settings(document)
    terms = _terms(document["terms"], ngrams)
    width = len(terms)
    idf = _numbers(document["idf"], width, "idf")
    if any(value <= 0 for value in idf):
        raise _fail("idf holds positive numbers")
    rows = document["coef"]
    if not isinstance(rows, list) or len(rows) != len(LABELS):
        raise _fail("coef holds one row per label")
    coef = tuple(_numbers(row, width, "a coef row") for row in rows)
    intercept = _numbers(document["intercept"], len(LABELS), "intercept")
    return TfidfModel(
        labels=tuple(labels),
        terms=terms,
        idf=idf,
        coef=coef,
        intercept=intercept,
        lowercase=lowercase,
        ngram_range=ngrams,
        sublinear_tf=sublinear,
        norm=norm,
    )


def document_of(
    *,
    labels: Sequence[str],
    terms: Sequence[str],
    idf: Sequence[float],
    coef: Sequence[Sequence[float]],
    intercept: Sequence[float],
    lowercase: bool,
    ngram_range: tuple[int, int],
    sublinear_tf: bool,
    norm: str | None,
) -> dict[str, object]:
    """`tfidf.json`'s content, as a trainer writes it."""
    return {
        "format": FORMAT,
        "labels": list(labels),
        "terms": list(terms),
        "idf": list(idf),
        "coef": [list(row) for row in coef],
        "intercept": list(intercept),
        "lowercase": lowercase,
        "ngram_range": list(ngram_range),
        "sublinear_tf": sublinear_tf,
        "norm": norm,
    }


class TfidfScorer:
    """A `tfidf` model version. `read` returns `tfidf.json`'s bytes from the verified
    bundle; it is called once, when the scorer loads."""

    kind = KIND
    remote = False  # scores in this process: the text goes nowhere
    prompt_style: str | None = None

    def __init__(self, *, name: str, version: str, read: Callable[[], bytes]) -> None:
        self.name = name
        self.version = version
        self._read = read
        self._model: TfidfModel | None = None

    def load(self) -> None:
        if self._model is None:
            self._model = parse(self._read())

    def score(self, text: str) -> ScoreResult:
        self.load()
        assert self._model is not None  # noqa: S101 - established by load()
        probabilities = self._model.probabilities(prepare(text))
        if not all(math.isfinite(value) for value in probabilities.values()):
            raise NonFiniteScoreError("the tfidf model gave a probability that is not a number")
        interested = probabilities[Label.INTERESTED.value]
        uncertain = probabilities[Label.UNCERTAIN.value]
        disengaged = probabilities[Label.DISENGAGED.value]
        verdict = (
            f"TF-IDF + logistic regression P(interested)={interested:.2f}, "
            f"P(uncertain)={uncertain:.2f}, P(disengaged)={disengaged:.2f}"
        )
        return ScoreResult(
            score=expected_interest(probabilities),
            verdict=verdict,
            details={
                "p_interested": interested,
                "p_uncertain": uncertain,
                "p_disengaged": disengaged,
            },
        )
