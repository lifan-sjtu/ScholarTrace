"""自注意力实验：冻结 DistilBERT + 线性探针 + 注意力归因。

目的：
1. 看 [CLS] 表示能否区分 positive / non-positive 与 adoption；
2. 看“目标方法名 token → 评价词 token”的注意力是否在正面句中更高。

用法：
    python scripts/self_attention_experiment.py

输出：data/evaluation/self_attention_experiment.json
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import torch
from transformers import AutoModel, AutoTokenizer

LABELS = Path("data/evaluation/citation_evidence_labeled.jsonl")
MODEL = "distilbert-base-uncased"
POS_WORDS = {
    "effective", "powerful", "excellent", "robust", "promising", "useful",
    "outstanding", "superior", "strong", "successful", "improve", "improves",
    "improved", "outperform", "outperforms", "state-of-the-art", "best",
}
NEG_WORDS = {
    "fail", "fails", "failed", "worse", "weak", "limited", "lack", "lacks",
    "neglect", "neglects", "overlook", "overlooks", "poor", "problem",
    "drawback", "degrade", "degrades", "error", "incorrect",
}
TARGET = re.compile(r"rgat|r-gat|sg-net|relational graph attention", re.I)


def load_rows() -> list[dict]:
    return [json.loads(line) for line in LABELS.read_text(encoding="utf-8").splitlines() if line.strip()]


def _word_spans(tokens: list[str]) -> list[tuple[str, list[int]]]:
    words: list[str] = []
    spans: list[list[int]] = []
    for index, token in enumerate(tokens):
        if token.startswith("##") and words:
            words[-1] += token[2:]
            spans[-1].append(index)
        else:
            words.append(token)
            spans.append([index])
    return list(zip(words, spans, strict=True))


def _indices(tokens: list[str], matcher) -> list[int]:
    return [index for word, span in _word_spans(tokens) if matcher(word.lower()) for index in span]


def encode(rows: list[dict]) -> tuple[np.ndarray, list[list[int]], list[list[int]], list[list[str]]]:
    tokenizer = AutoTokenizer.from_pretrained(MODEL)
    model = AutoModel.from_pretrained(MODEL, output_attentions=True)
    model.eval()
    vecs: list[np.ndarray] = []
    target_indices: list[list[int]] = []
    eval_indices: list[list[int]] = []
    tokens_all: list[list[str]] = []
    with torch.no_grad():
        for row in rows:
            encoded = tokenizer(
                row["quote"], return_tensors="pt", truncation=True, max_length=256, padding=True
            )
            output = model(**encoded)
            hidden = output.last_hidden_state[0, 0].numpy()
            vecs.append(hidden)
            tokens = tokenizer.convert_ids_to_tokens(encoded["input_ids"][0])
            tokens_all.append(tokens)
            target_indices.append(_indices(tokens, lambda word: bool(TARGET.search(word))))
            eval_indices.append(
                _indices(
                    tokens,
                    lambda word: word.strip(".,;:()[]") in POS_WORDS or word.strip(".,;:()[]") in NEG_WORDS,
                )
            )
    return np.stack(vecs), target_indices, eval_indices, tokens_all


def attention_scores(rows: list[dict], target_indices: list[list[int]], eval_indices: list[list[int]]) -> list[float]:
    tokenizer = AutoTokenizer.from_pretrained(MODEL)
    model = AutoModel.from_pretrained(MODEL, output_attentions=True)
    model.eval()
    scores: list[float] = []
    with torch.no_grad():
        for row, targets, evals in zip(rows, target_indices, eval_indices, strict=True):
            if not targets or not evals:
                scores.append(float("nan"))
                continue
            encoded = tokenizer(row["quote"], return_tensors="pt", truncation=True, max_length=256, padding=True)
            output = model(**encoded)
            attn = torch.stack(output.attentions).mean(dim=(0, 1, 2)).numpy()
            denom = attn[targets].sum() + 1e-12
            score = attn[np.ix_(targets, evals)].sum() / denom
            scores.append(float(score))
    return scores


def softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def fit_logreg(X: np.ndarray, y: np.ndarray, iterations: int = 400, lr: float = 0.2) -> tuple[np.ndarray, np.ndarray]:
    n, d = X.shape
    classes = np.unique(y)
    W = np.zeros((d, len(classes)))
    b = np.zeros(len(classes))
    weights = np.array([1.0 / max(1, (y == c).sum()) for c in classes])
    weights = weights / weights.sum()
    Y = np.eye(len(classes))[np.searchsorted(classes, y)]
    for _ in range(iterations):
        p = softmax(X @ W + b)
        grad = X.T @ ((p - Y) * weights) / n
        W -= lr * grad
        b -= lr * (((p - Y) * weights).sum(axis=0) / n)
    return W, b


def metrics(y: np.ndarray, pred: np.ndarray) -> dict:
    classes = np.unique(y)
    f1s = []
    per = {}
    for c in classes:
        tp = int(((pred == c) & (y == c)).sum())
        fp = int(((pred == c) & (y != c)).sum())
        fn = int(((pred != c) & (y == c)).sum())
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        f1s.append(f1)
        per[str(c)] = {"precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4)}
    return {"accuracy": round(float((pred == y).mean()), 4), "macro_f1": round(float(np.mean(f1s)), 4), "per_class": per}


def cv(X: np.ndarray, y: np.ndarray, folds: int = 5) -> dict:
    rng = np.random.default_rng(42)
    idx = np.arange(len(y))
    rng.shuffle(idx)
    parts = np.array_split(idx, folds)
    preds = np.zeros_like(y)
    for i in range(folds):
        test = parts[i]
        train = np.concatenate([parts[j] for j in range(folds) if j != i])
        W, b = fit_logreg(X[train], y[train])
        scores = X[test] @ W + b
        preds[test] = np.unique(y)[scores.argmax(axis=1)]
    return metrics(y, preds)


def main() -> int:
    rows = load_rows()
    X, targets, evals, tokens = encode(rows)
    X = (X - X.mean(axis=0)) / (X.std(axis=0) + 1e-8)
    y_pos = np.array([1 if r.get("sentiment_label") == "positive" else 0 for r in rows])
    y_adopt = np.array([1 if r.get("adoption_label") else 0 for r in rows])

    attn = attention_scores(rows, targets, evals)
    pos_scores = [s for s, y in zip(attn, y_pos, strict=True) if y == 1 and not np.isnan(s)]
    non_scores = [s for s, y in zip(attn, y_pos, strict=True) if y == 0 and not np.isnan(s)]
    result = {
        "n": len(rows),
        "positive": int(y_pos.sum()),
        "adoption_count": int(y_adopt.sum()),
        "sentiment_positive_vs_rest": cv(X, y_pos),
        "adoption": cv(X, y_adopt),
        "attention_target_to_eval": {
            "n_scored": int(len(pos_scores) + len(non_scores)),
            "positive_mean": round(float(np.mean(pos_scores)), 4) if pos_scores else None,
            "non_positive_mean": round(float(np.mean(non_scores)), 4) if non_scores else None,
        },
        "examples": [
            {"quote": r["quote"][:160], "label": r.get("sentiment_label"), "score": round(s, 4)}
            for r, s in zip(rows, attn, strict=True)
            if not np.isnan(s)
        ][:20],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    Path("data/evaluation/self_attention_experiment.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
