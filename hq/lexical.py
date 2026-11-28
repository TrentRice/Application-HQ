"""Keyword (tf-idf style) matching between job requirement lines and your experience facts.

The sentence embeddings used for scoring capture meaning but blur specific terms:
"experience with Statcast" and "experience with TrackMan" look almost the same to
them, and "Strong proficiency in R or Python" is too short and vague to land near any
bullet. This module does the opposite check: how much of a requirement line's
specific vocabulary appears in one of your bullets.

Each word is weighted by its inverse document frequency (idf) across all requirement
lines in your job list, so terms that appear in a few postings ("Statcast", "ETL",
"Bayesian") count far more than ones in many. Generic job-posting words ("experience",
"knowledge", "skills", "develop") never count. Words are reduced to a rough stem so
that "modeling", "models" and "modelled" match.

coverage(line, fact) = idf-weight of the line's terms found in the fact / idf-weight of all its terms

A coverage is only reported when the line and fact share at least two such terms, so a
single common word can't produce a match.
"""

from __future__ import annotations

import math
import re
from collections import Counter

_STOP = set("""
a about above after again against all also am an and any are as at be because been before being below
between both but by can could did do does doing down during each either etc few for from further had
has have having he her here hers herself him himself his how i if in into is it its itself just me more
most my myself no nor not of off on once only or other our ours ourselves out over own same she should
so some such than that the their theirs them themselves then there these they this those through to too
under until up very was we were what when where which while who whom why will with would you your yours
yourself yourselves us like using use used via per one two three
""".split())

# Words that describe a job posting rather than a skill: never counted as shared terms
_GENERIC = set("""
ability able abilities experience experienced knowledge knowledgeable skill skills skilled proficiency
proficient strong excellent good great solid demonstrated proven familiarity familiar understanding
understand background expertise expert prior preferred prefer required require requirement requirements
must plus ideal ideally candidate candidates role position team teams work working works build builds
building develop develops developing development maintain maintaining support supporting help helping
create creating provide providing ensure ensuring including include includes various related relevant
effective effectively strong year years minimum least new well across within based level high highly key
excel opportunity opportunities responsibility responsibilities responsible duties duty organization
company department staff member members time part day days week weeks other others similar etc
""".split())

# Short tokens that are real tools and must survive the length filter
_KEEP_SHORT = {"r", "c", "ml", "ai", "bi", "qa", "go", "xg", "c++", "c#", "d3", "3d", "etl", "sql", "api", "aws",
               "gcp", "nlp", "dbt", "war", "ops", "kpi", "dax", "erp", "ab"}

_SUFFIXES = ("izations", "ization", "ational", "fulness", "iveness", "ations", "ation", "ments", "ment",
             "ingly", "ities", "ity", "ings", "ing", "ers", "er", "ies", "ied", "ed", "es", "ly", "s")


def _stem(word: str) -> str:
    """A deliberately light stemmer: strips common endings, never below four letters."""
    if len(word) <= 4 or not word.isalpha():
        return word
    for suf in _SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 4:
            word = word[: -len(suf)]
            if suf in ("ies", "ied", "ities", "ity"):
                word += "i"
            break
    if len(word) > 4 and word[-1] == word[-2] and word[-1] != "s":  # modell -> model, plann -> plan
        word = word[:-1]
    return word


_GENERIC_STEMS = {_stem(w) for w in _GENERIC} | _GENERIC


def tokens(text: str) -> list[str]:
    """Lowercased, stemmed content words (stop words and generic posting words removed)."""
    raw = re.findall(r"[a-z0-9][a-z0-9+#&.-]*[a-z0-9+#]|[a-z0-9]", text.lower())
    out = []
    for t in raw:
        t = t.strip(".-")
        if t in _STOP or (len(t) < 3 and t not in _KEEP_SHORT) or t.isdigit():
            continue
        s = _stem(t)
        if t in _GENERIC or s in _GENERIC_STEMS:
            continue
        out.append(s)
    return out


class Lexical:
    """Idf-weighted term coverage of requirement lines by experience facts."""

    def __init__(self, fact_texts: list[str], corpus_lines: list[str]):
        self.fact_terms = [set(tokens(t)) for t in fact_texts]
        df = Counter(t for line in corpus_lines for t in set(tokens(line)))
        self._n = len(corpus_lines)
        self._df = df

    def idf(self, term: str) -> float:
        return math.log((self._n + 1) / (self._df.get(term, 0) + 1)) + 1

    def coverage(self, lines: list[str]):
        """lines x facts matrix of coverages (0 where fewer than two terms are shared)."""
        import numpy as np

        out = np.zeros((len(lines), len(self.fact_terms)), dtype="float32")
        for i, line in enumerate(lines):
            terms = set(tokens(line))
            total = sum(self.idf(t) for t in terms)
            if not total:
                continue
            for k, fterms in enumerate(self.fact_terms):
                shared = terms & fterms
                if len(shared) >= 2:
                    out[i, k] = sum(self.idf(t) for t in shared) / total
        return out

    def shared_terms(self, line: str, k_fact: int, k: int = 4) -> list[str]:
        """The rarest terms a line and a fact share, for explaining a keyword match."""
        shared = set(tokens(line)) & self.fact_terms[k_fact]
        return sorted(shared, key=lambda t: -self.idf(t))[:k]
