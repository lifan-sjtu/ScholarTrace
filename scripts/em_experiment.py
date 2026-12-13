"""半监督 EM 实验：引用采用分类（adoption_label）。

用 120 条 AI 复核标注做有监督初始化，把未标注引用句当作隐变量，
做多项式朴素贝叶斯 EM，比较：
- supervised：只用标注；
- em：标注 + 未标注软标签。

用法：
    python scripts/em_experiment.py

输出：data/evaluation/em_experiment.json
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import numpy as np

STOP = set("a an the of for with from into over under between and or to in on via based using our their this that these those we you they is are was were be been as by at".split())
TOKEN = re.compile(r"[a-z][a-z-]{2,}")


def tokens(text: str) -> list[str]:
    words = [w for w in TOKEN.findall((text or "").lower()) if w not in STOP]
    return words + [f"{a}_{b}" for a, b in zip(words, words[1:], strict=False)]


def build_vocab(texts: list[str], min_df: int = 2, max_features: int = 3000) -> dict[str, int]:
    df: Counter[str] = Counter()
    for text in texts:
        df.update(set(tokens(text)))
    items = [(w, c) for w, c in df.items() if c >= min_df]
    items.sort(key=lambda x: (-x[1], x[0]))
    return {w: i for i, (w, _) in enumerate(items[:max_features])}


def count_matrix(texts: list[str], vocab: dict[str, int]) -> np.ndarray:
    X = np.zeros((len(texts), len(vocab)), dtype=np.float64)
    for i, text in enumerate(texts):
        for token in tokens(text):
            j = vocab.get(token)
            if j is not None:
                X[i, j] += 1
    return X


def fit_nb(X: np.ndarray, y: np.ndarray, n_classes: int, alpha: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    n, v = X.shape
    class_count = np.zeros(n_classes)
    feature_count = np.zeros((n_classes, v))
    for c in range(n_classes):
        mask = y == c
        class_count[c] = mask.sum()
        feature_count[c] = X[mask].sum(axis=0)
    log_prior = np.log((class_count + 1.0) / (n + n_classes))
    log_prob = np.log((feature_count + alpha) / (feature_count.sum(axis=1, keepdims=True) + alpha * v))
    return log_prior, log_prob


def em_fit(
    X_l: np.ndarray,
    y_l: np.ndarray,
    X_u: np.ndarray,
    n_classes: int = 2,
    alpha: float = 1.0,
    iterations: int = 10,
    update_prior: bool = True,
) -> tuple[np.ndarray, np.ndarray, list[float]]:
    log_prior, log_prob = fit_nb(X_l, y_l, n_classes, alpha)
    history: list[float] = []
    n_l, v = X_l.shape
    n_u = X_u.shape[0]
    labeled_counts = np.stack([X_l[y_l == c].sum(axis=0) for c in range(n_classes)])
    labeled_class_counts = np.array([(y_l == c).sum() for c in range(n_classes)], dtype=float)
    for _ in range(iterations):
        joint = X_u @ log_prob.T + log_prior
        joint -= joint.max(axis=1, keepdims=True)
        post = np.exp(joint)
        post /= post.sum(axis=1, keepdims=True)
        history.append(float(np.log(np.exp(joint).sum(axis=1) + 1e-12).sum()))
        soft_counts = X_u.T @ post
        feature_count = labeled_counts + soft_counts.T
        class_count = labeled_class_counts + post.sum(axis=0)
        if update_prior:
            log_prior = np.log((class_count + 1.0) / (n_l + n_u + n_classes))
        log_prob = np.log((feature_count + alpha) / (feature_count.sum(axis=1, keepdims=True) + alpha * v))
    return log_prior, log_prob, history


def predict(X: np.ndarray, log_prior: np.ndarray, log_prob: np.ndarray) -> np.ndarray:
    scores = X @ log_prob.T + log_prior
    return scores.argmax(axis=1)


def metrics(y: np.ndarray, pred: np.ndarray) -> dict:
    tp = int(((pred == 1) & (y == 1)).sum())
    fp = int(((pred == 1) & (y == 0)).sum())
    fn = int(((pred == 0) & (y == 1)).sum())
    tn = int(((pred == 0) & (y == 0)).sum())
    acc = (tp + tn) / max(1, len(y))
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else 0.0
    return {"accuracy": round(acc, 4), "precision": round(precision, 4) if precision is not None else None,
            "recall": round(recall, 4) if recall is not None else None, "f1": round(f1, 4)}


def main() -> int:
    labeled = [json.loads(line) for line in Path("data/evaluation/citation_evidence_labeled.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    unlabeled = [x["quote"] for x in json.loads(Path("data/evaluation/mined_body.json").read_text(encoding="utf-8"))]
    seen = {x["quote"][:200] for x in labeled}
    unlabeled = [q for q in unlabeled if q[:200] not in seen]
    texts = [x["quote"] for x in labeled]
    y = np.array([1 if x.get("adoption_label") else 0 for x in labeled])
    vocab = build_vocab(texts + unlabeled)
    X = count_matrix(texts, vocab)
    X_u = count_matrix(unlabeled, vocab)

    # 分层 5 折
    rng = np.random.default_rng(42)
    pos = np.where(y == 1)[0].tolist()
    neg = np.where(y == 0)[0].tolist()
    rng.shuffle(pos)
    rng.shuffle(neg)
    folds = [pos[i::5] + neg[i::5] for i in range(5)]
    sup_scores, em_scores = [], []
    for i in range(5):
        test_idx = np.array(folds[i])
        train_idx = np.array([j for k in range(5) if k != i for j in folds[k]])
        lp_s, lprob_s = fit_nb(X[train_idx], y[train_idx], 2)
        pred_s = predict(X[test_idx], lp_s, lprob_s)
        sup_scores.append(metrics(y[test_idx], pred_s))

        lp_e, lprob_e, _ = em_fit(X[train_idx], y[train_idx], X_u, iterations=10)
        pred_e = predict(X[test_idx], lp_e, lprob_e)
        em_scores.append(metrics(y[test_idx], pred_e))

    def avg(items, key):
        vals = [x[key] for x in items if x[key] is not None]
        return round(sum(vals) / len(vals), 4) if vals else None

    # 参数扫描：全量/过滤未标注、是否更新先验、迭代次数
    cue = re.compile(r"\b(adopt|use|used|uses|employ|apply|applied|follow|build|leverage|incorporate)\b", re.I)
    X_u_filtered = count_matrix([q for q in unlabeled if cue.search(q)], vocab)
    sweep = []
    for name, Xu in [("all", X_u), ("adoption_cue", X_u_filtered)]:
        for update_prior in [True, False]:
            for iters in [1, 3, 5, 10]:
                scores = []
                for i in range(5):
                    test_idx = np.array(folds[i])
                    train_idx = np.array([j for k in range(5) if k != i for j in folds[k]])
                    lp, lprob, _ = em_fit(X[train_idx], y[train_idx], Xu, iterations=iters, update_prior=update_prior)
                    scores.append(metrics(y[test_idx], predict(X[test_idx], lp, lprob)))
                sweep.append({
                    "unlabeled": name, "update_prior": update_prior, "iterations": iters,
                    **{k: avg(scores, k) for k in ["accuracy", "precision", "recall", "f1"]},
                })
    print(json.dumps(sweep, ensure_ascii=False, indent=2))

    summary = {"n_labeled": len(texts), "n_unlabeled": len(unlabeled), "vocab": len(vocab),
               "positive": int(y.sum()), "folds": 5,
               "supervised": {k: avg(sup_scores, k) for k in ["accuracy", "precision", "recall", "f1"]},
               "em": {k: avg(em_scores, k) for k in ["accuracy", "precision", "recall", "f1"]},
               "sweep": sweep}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    Path("data/evaluation/em_experiment.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
