"""Learn which job-posting lines are real requirements, from your own labels.

    python -m hq.line_model status      # labels so far and how the classifier is doing
    python -m hq.line_model train       # train and evaluate now

Each requirement line on a job page has a "counts / doesn't count" toggle. Your labels
are stored in data/jobs.db (table line_labels) and:

  1. always win: a labeled line is treated the way you said, in every posting it appears in;
  2. train a classifier once there are enough of them (MIN_LABELS, with at least
     MIN_PER_CLASS of each kind).

The classifier is a logistic regression on two kinds of features: the sentence embedding of
the line (its meaning) and its word/phrase tf-idf (wording such as "thanks for your
interest" or "reports to:"). Lines the hand-written rules classify confidently are added as
weaker training examples.

It is evaluated honestly before it is used: cross-validation grouped by job (no posting's
lines are in both training and test), on your labels only, comparing the deployed decision
(classifier when it is sure, rules otherwise) with the rules alone. It replaces the rules only
if it does better at finding "doesn't count" lines (F1). It retrains after every
RETRAIN_EVERY new labels and with the daily job check.
"""

from __future__ import annotations

import json
import pickle
import re
import subprocess
import sys
import time
from contextlib import closing

from . import jobs
from .paths import DATA, ROOT

MODEL_FILE = DATA / "line_model.pkl"
STATUS_FILE = DATA / "line_model.json"
MIN_LABELS = 150
MIN_PER_CLASS = 25
RETRAIN_EVERY = 25
SURE = 0.6  # the classifier decides only when at least this sure either way; otherwise the rules do

_SCHEMA = """
CREATE TABLE IF NOT EXISTS line_labels (
    key        TEXT PRIMARY KEY,
    line       TEXT NOT NULL,
    counts     INTEGER NOT NULL,
    source     TEXT NOT NULL DEFAULT 'you',
    job_id     TEXT,
    created_at REAL NOT NULL
)
"""


def key(line: str) -> str:
    """Labels match a line wherever it appears, ignoring bullets, spacing and case."""
    return re.sub(r"\s+", " ", re.sub(r"^[\s•\-–*·]+", "", line)).strip().lower()


def _con():
    con = jobs.connect()
    con.execute(_SCHEMA)
    return con


def set_label(line: str, counts: bool | None, job_id: str = "", source: str = "you") -> None:
    """Record that a line counts (True) or doesn't (False) as a requirement; None removes the label."""
    with closing(_con()) as con, con:
        if counts is None:
            con.execute("DELETE FROM line_labels WHERE key = ?", (key(line),))
        else:
            con.execute(
                "INSERT INTO line_labels (key, line, counts, source, job_id, created_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET counts = excluded.counts, source = excluded.source, "
                "job_id = COALESCE(NULLIF(excluded.job_id, ''), line_labels.job_id), created_at = excluded.created_at",
                (key(line), line.strip(), int(counts), source, job_id, time.time()),
            )


def labels() -> dict[str, dict]:
    with closing(_con()) as con:
        return {r["key"]: dict(r) for r in con.execute("SELECT * FROM line_labels")}


def jobs_with_line(line: str) -> list[str]:
    """Ids of the jobs whose posting contains this line (they need rescoring when it's labeled)."""
    k = key(line)
    return [j["id"] for j in jobs.list_jobs() if k in {key(x) for x in jobs.requirement_lines(j["description"])}]


# ---- Training data ------------------------------------------------------------------------------

def _weak_label(line: str) -> int | None:
    """What the confident, wording-based rules say about a line: 0 doesn't count, 1 counts, None unsure."""
    plain = line.strip(" -•")
    if (jobs._PROCESS.search(line) or (jobs.find_salary(line) and len(line.split()) <= 14)
            or jobs._JOB_DETAILS.match(plain) or jobs._LOCATION.search(line) or line.rstrip().endswith(":")
            or jobs._is_heading(line)
            or (jobs._POSTING_INTRO.search(line) and not jobs._SKILL_HINT.search(jobs._POSTING_INTRO.sub(" ", line)))):
        return 0
    if jobs._DUTY_VERB.match(plain) or jobs._REQUIREMENT_HINT.search(line):
        return 1
    return None


def _dataset() -> list[tuple[str, int, str, bool]]:
    """(line, counts, job group, is_your_label). Degree/years lines are handled separately and left out."""
    lab = labels()
    rows = [(v["line"], int(v["counts"]), v["job_id"] or k, True) for k, v in lab.items()
            if not jobs._education_or_years(v["line"])]
    seen = set(lab)
    for j in jobs.list_jobs():
        for line in jobs.requirement_lines(j["description"]):
            k = key(line)
            if k in seen or jobs._education_or_years(line):
                continue
            seen.add(k)
            y = _weak_label(line)
            if y is not None:
                rows.append((line, y, j["id"], False))
    return rows


def _embed(lines: list[str]):
    import numpy as np

    from .index import _embedder

    e = np.asarray(_embedder().encode(lines, batch_size=64), dtype="float32")
    return e / (np.linalg.norm(e, axis=1, keepdims=True) + 1e-9)


class LineModel:
    """Logistic regression on [sentence embedding | word and phrase tf-idf]."""

    def __init__(self):
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression

        self.vec = TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True)
        self.clf = LogisticRegression(C=1.0, class_weight="balanced", max_iter=3000)

    def _x(self, lines, emb, fit=False):
        from scipy.sparse import csr_matrix, hstack

        words = self.vec.fit_transform(lines) if fit else self.vec.transform(lines)
        return hstack([csr_matrix(emb), words]).tocsr()

    def fit(self, lines, emb, y):
        self.clf.fit(self._x(lines, emb, fit=True), y)
        return self

    def prob_not(self, lines, emb):
        """Probability that each line does NOT count as a requirement."""
        proba = self.clf.predict_proba(self._x(lines, emb))
        return proba[:, list(self.clf.classes_).index(0)]

    def telling_phrases(self, n: int = 12) -> list[str]:
        """Words and phrases that push a line most toward "doesn't count"."""
        coef = self.clf.coef_[0][-len(self.vec.vocabulary_):]  # positive = counts (class 1)
        names = self.vec.get_feature_names_out()
        return [names[i] for i in coef.argsort()[:n]]


def _decide(rule_kinds, probs):
    """The deployed decision per line: True = doesn't count."""
    out = []
    for k, p in zip(rule_kinds, probs):
        if p >= SURE:
            out.append(True)
        elif p <= 1 - SURE:
            out.append(k == "condition")  # conditions stay flagged for you to check
        else:
            out.append(bool(k))
    return out


def _scores(truth_not, pred_not) -> dict:
    tp = sum(1 for t, p in zip(truth_not, pred_not) if t and p)
    fp = sum(1 for t, p in zip(truth_not, pred_not) if not t and p)
    fn = sum(1 for t, p in zip(truth_not, pred_not) if t and not p)
    correct = sum(1 for t, p in zip(truth_not, pred_not) if t == p)
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3),
            "accuracy": round(correct / len(truth_not), 3) if truth_not else 0.0}


def evaluate(rows, emb) -> dict:
    """Grouped cross-validation on your labels: classifier+rules vs rules alone."""
    import numpy as np
    from sklearn.model_selection import GroupKFold

    yours = np.array([i for i, r in enumerate(rows) if r[3]])
    groups = np.array([rows[i][2] for i in yours])
    folds = GroupKFold(n_splits=min(5, len(set(groups))))
    lines = [r[0] for r in rows]
    rule_kinds = jobs.classify_lines(lines, emb, learned=False)
    truth, pred_model, pred_rules = [], [], []
    for _, test_pos in folds.split(yours, groups=groups):
        test = yours[test_pos]
        test_groups = {rows[i][2] for i in test}
        train = [i for i, r in enumerate(rows) if r[2] not in test_groups]
        if len({rows[i][1] for i in train}) < 2:
            continue
        m = LineModel().fit([lines[i] for i in train], emb[train], [rows[i][1] for i in train])
        probs = m.prob_not([lines[i] for i in test], emb[test])
        truth += [rows[i][1] == 0 for i in test]
        pred_model += _decide([rule_kinds[i] for i in test], probs)
        pred_rules += [bool(rule_kinds[i]) for i in test]
    return {"model": _scores(truth, pred_model), "rules": _scores(truth, pred_rules), "tested_lines": len(truth)}


# ---- Training and status ------------------------------------------------------------------------

def status() -> dict:
    return json.loads(STATUS_FILE.read_text(encoding="utf-8")) if STATUS_FILE.exists() else {}


def label_counts() -> tuple[int, int]:
    """(doesn't count, counts) among your labels."""
    lab = [v for v in labels().values() if not jobs._education_or_years(v["line"])]
    n_not = sum(1 for v in lab if not v["counts"])
    return n_not, len(lab) - n_not


def train() -> dict:
    was_active = status().get("active", False)
    n_not, n_counts = label_counts()
    st = {"trained_at": time.time(), "labels": n_not + n_counts, "not": n_not, "counts": n_counts, "active": False}
    if n_not + n_counts < MIN_LABELS or min(n_not, n_counts) < MIN_PER_CLASS:
        st["reason"] = (f"needs {MIN_LABELS} of your labels with at least {MIN_PER_CLASS} of each kind "
                        f"(have {n_not} doesn't count, {n_counts} counts)")
    else:
        rows = _dataset()
        emb = _embed([r[0] for r in rows])
        metrics = evaluate(rows, emb)
        model = LineModel().fit([r[0] for r in rows], emb, [r[1] for r in rows])
        _save(model)
        st.update(metrics=metrics, weak_examples=sum(1 for r in rows if not r[3]),
                  telling_phrases=model.telling_phrases())
        st["active"] = metrics["model"]["f1"] > metrics["rules"]["f1"]
        st["reason"] = ("classifier beats the rules on held-out jobs" if st["active"]
                        else "classifier doesn't beat the rules yet; keep labeling")
    STATUS_FILE.write_text(json.dumps(st, indent=2) + "\n", encoding="utf-8")
    if st["active"] or was_active:
        jobs.score_jobs(rescore_all=True)
    return st


def needs_training() -> bool:
    n_not, n_counts = label_counts()
    total = n_not + n_counts
    last = status().get("labels")
    if last is None:
        return total >= MIN_LABELS
    return total - last >= RETRAIN_EVERY or (total >= MIN_LABELS and not status().get("metrics"))


def train_in_background() -> None:
    subprocess.Popen([sys.executable, "-m", "hq.line_model", "train"], cwd=ROOT, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


# ---- Using it -----------------------------------------------------------------------------------

def _save(model: "LineModel") -> None:
    """Store the fitted parts, not the class: training runs as `python -m hq.line_model`, where the class
    would be pickled as __main__.LineModel and couldn't be loaded by the app. Written to a temporary file
    and renamed, so a reader never sees a half-written model."""
    tmp = MODEL_FILE.with_suffix(".tmp")
    tmp.write_bytes(pickle.dumps({"vec": model.vec, "clf": model.clf}))
    tmp.replace(MODEL_FILE)


def _load() -> "LineModel":
    parts = pickle.loads(MODEL_FILE.read_bytes())
    model = LineModel()
    model.vec, model.clf = parts["vec"], parts["clf"]
    return model


_loaded: dict = {"mtime": None, "model": None}


def active_model():
    """The trained classifier if it's in use and loads; otherwise None (the rules decide)."""
    if not status().get("active") or not MODEL_FILE.exists():
        return None
    mtime = MODEL_FILE.stat().st_mtime
    if _loaded["mtime"] != mtime:
        try:
            _loaded.update(mtime=mtime, model=_load())
        except Exception:  # an old or damaged file: fall back to the rules until the next training
            _loaded.update(mtime=mtime, model=None)
    return _loaded["model"]


def apply(lines: list[str], emb, rule_kinds: list[str]) -> list[str]:
    """Final kind per line: your labels first, then the classifier when sure, then the rules."""
    lab = labels()
    model = active_model()
    probs = model.prob_not(lines, emb) if model is not None and lines else None
    out = []
    for i, (line, kind) in enumerate(zip(lines, rule_kinds)):
        mine = lab.get(key(line))
        if kind in ("education", "years"):
            out.append(kind)
        elif mine is not None:
            out.append("" if mine["counts"] else "marked by you")
        elif probs is not None and probs[i] >= SURE:
            out.append(kind or "not a requirement (learned)")
        elif probs is not None and probs[i] <= 1 - SURE:
            out.append("condition" if kind == "condition" else "")
        else:
            out.append(kind)
    return out


def describe() -> str:
    n_not, n_counts = label_counts()
    st = status()
    text = f"Labels: {n_not + n_counts} ({n_not} doesn't count, {n_counts} counts)"
    if not st.get("metrics"):
        need = max(0, MIN_LABELS - n_not - n_counts)
        return text + f" · classifier: not trained yet, needs {need} more labels" + (
            f" (and at least {MIN_PER_CLASS} of each kind)" if min(n_not, n_counts) < MIN_PER_CLASS else "")
    m, r = st["metrics"]["model"], st["metrics"]["rules"]
    state = "in use" if st["active"] else "not in use"
    return (text + f" · classifier {state}: F1 {m['f1']:.2f} vs rules {r['f1']:.2f} at finding \"doesn't count\" "
            f"lines, on {st['metrics']['tested_lines']} held-out lines")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "train":
        result = train()
        print(json.dumps({k: v for k, v in result.items() if k != "telling_phrases"}, indent=2))
    elif len(sys.argv) > 1 and sys.argv[1] == "status":
        print(describe())
    else:
        print(__doc__)
