"""Word splitting for keyword search, shared by documents and queries."""

import re
from functools import lru_cache

from pythainlp.corpus import thai_stopwords
from pythainlp.tokenize import word_tokenize

_RUNS = re.compile(r"[\u0E00-\u0E7F]+|[^\W_]+")
_THAI = re.compile(r"[\u0E00-\u0E7F]")
_ENGLISH_STOPWORDS = frozenset(
    "a an and are as at be by can could did do does for from had has have how i if in is it its "
    "me my of on or our should that the their them there these they this to was we were what "
    "when where which who why will with would you your".split()
)


@lru_cache(maxsize=1)
def _stopwords() -> frozenset[str]:
    return _ENGLISH_STOPWORDS | thai_stopwords()


def tokenize(text: str) -> list[str]:
    words: list[str] = []
    for run in _RUNS.findall(text.lower()):
        if _THAI.match(run):
            words += [w.strip() for w in word_tokenize(run, engine="newmm") if w.strip()]
        else:
            # Light plural folding: "laptops" should find "laptop".
            plural = len(run) > 3 and run.endswith("s") and not run.endswith("ss")
            words.append(run[:-1] if plural else run)
    return [w for w in words if w not in _stopwords()] or words
