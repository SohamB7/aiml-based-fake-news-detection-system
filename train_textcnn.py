"""TextCNN comparison model (NumPy only, no extra dependency)."""
import argparse, json, re
from collections import Counter
from pathlib import Path
import numpy as np, pandas as pd
from sklearn.model_selection import train_test_split

rng = np.random.default_rng(42)
VOCAB, EMB, FILTERS, SEQ, BATCH, EPOCHS, LRATE = 15000, 64, 64, 200, 128, 6, 0.001
KERNELS = (3, 5, 7)

def tokenize(texts, vocab):
    out = np.zeros((len(texts), SEQ), dtype=np.int32)
    for i, t in enumerate(texts):
        ids = [vocab[w] for w in t.split()[:SEQ] if w in vocab]
        out[i, :len(ids)] = ids
    return out

class TextCNN:
    def __init__(self, vocab_size):
        s = lambda *shape: (rng.normal(0, np.sqrt(2.0/shape[0]), shape)).astype(np.float32)
        self.P = {"emb": (rng.normal(0, 0.05, (vocab_size, EMB))).astype(np.float32),
                  "fc_w": s(FILTERS*len(KERNELS), 1), "fc_b": np.zeros(1, np.float32)}
        for k in KERNELS:
            self.P[f"conv{k}_w"] = s(k*EMB, FILTERS)
            self.P[f"conv{k}_b"] = np.zeros(FILTERS, np.float32)
        self.P["emb"][0] = 0
        self.m = {k: np.zeros_like(v) for k, v in self.P.items()}
        self.v = {k: np.zeros_like(v) for k, v in self.P.items()}
        self.step = 0

    def forward(self, X, train=False):
        B = X.shape[0]
        E = self.P["emb"][X]                       # B,L,D
        mask = (X > 0)
        pooled, cache = [], []
        for k in KERNELS:
            T = SEQ - k + 1
            cols = np.lib.stride_tricks.sliding_window_view(E, k, axis=1)  # B,T,D,k
            cols = cols.transpose(0, 1, 3, 2).reshape(B*T, k*EMB)
            act = cols @ self.P[f"conv{k}_w"] + self.P[f"conv{k}_b"]      # B*T,F
            act = act.reshape(B, T, FILTERS)
            win_mask = np.lib.stride_tricks.sliding_window_view(mask, k, axis=1).any(axis=2)
            act = np.where(win_mask[:, :, None], act, -1e9)
            relu = np.maximum(act, 0)
            amax = relu.argmax(axis=1)                                    # B,F
            pooled.append(relu.max(axis=1))
            cache.append((k, cols, act, amax, win_mask))
        H = np.concatenate(pooled, axis=1)                                # B,192
        drop_mask = None
        if train:
            drop_mask = (rng.random(H.shape) > 0.4).astype(np.float32) / 0.6
            H = H * drop_mask
        logit = (H @ self.P["fc_w"] + self.P["fc_b"]).ravel()
        return logit, (X, E, cache, H, drop_mask)

    def backward(self, cache, dlogit):
        X, E, conv_cache, H, drop_mask = cache
        B = X.shape[0]
        G = {k: np.zeros_like(v) for k, v in self.P.items()}
        G["fc_w"] = H.T @ dlogit[:, None]
        G["fc_b"] = np.array([dlogit.sum()], np.float32)
        dH = dlogit[:, None] @ self.P["fc_w"].T
        if drop_mask is not None:
            dH = dH * drop_mask
        dE = np.zeros_like(E)
        for ci, (k, cols, act, amax, win_mask) in enumerate(conv_cache):
            T = SEQ - k + 1
            dpool = dH[:, ci*FILTERS:(ci+1)*FILTERS]                      # B,F
            dact = np.zeros((B, T, FILTERS), np.float32)
            np.put_along_axis(dact, amax[:, None, :], dpool[:, None, :], axis=1)
            dact = dact * (act > 0) * win_mask[:, :, None]
            dact2 = dact.reshape(B*T, FILTERS)
            G[f"conv{k}_w"] = cols.T @ dact2
            G[f"conv{k}_b"] = dact2.sum(axis=0)
            dcols = (dact2 @ self.P[f"conv{k}_w"].T).reshape(B, T, k, EMB)
            for j in range(k):
                dE[:, j:j+T] += dcols[:, :, j]
        np.add.at(G["emb"], X.ravel(), dE.reshape(-1, EMB))
        G["emb"][0] = 0
        return G

    def adam(self, G):
        self.step += 1
        for k in self.P:
            g = G[k] / max(1, 1)  # grads already batch-scaled via dlogit/B
            self.m[k] = 0.9*self.m[k] + 0.1*g
            self.v[k] = 0.999*self.v[k] + 0.001*g*g
            mh = self.m[k] / (1 - 0.9**self.step)
            vh = self.v[k] / (1 - 0.999**self.step)
            self.P[k] -= LRATE * mh / (np.sqrt(vh) + 1e-8)
        self.P["emb"][0] = 0

    def predict_proba(self, X):
        probs = []
        for i in range(0, len(X), 512):
            logit, _ = self.forward(X[i:i+512])
            probs.append(1/(1+np.exp(-logit)))
        return np.concatenate(probs)


def clean(t):
    if not isinstance(t, str):
        return ""
    t = re.sub(r"https?://\S+|www\.\S+", " ", t.lower())
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", t)).strip()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", required=True)
    ap.add_argument("--test", default="")
    ap.add_argument("--epochs", type=int, default=EPOCHS)
    args = ap.parse_args()
    train = pd.read_csv(args.train)[["text", "label"]]
    texts = [clean(t) for t in train["text"].fillna("")]
    counter = Counter(w for t in texts for w in t.split())
    vocab = {w: i+1 for i, (w, c) in enumerate(counter.most_common(VOCAB)) if c >= 2}
    X = tokenize(texts, vocab); y = train["label"].values.astype(np.float32)
    idx = np.arange(len(X))
    core_idx, val_idx = train_test_split(idx, test_size=0.10, random_state=42, stratify=y)
    model = TextCNN(len(vocab)+1); best = (0.0, None)
    for epoch in range(args.epochs):
        perm = rng.permutation(core_idx)
        for i in range(0, len(perm), BATCH):
            b = perm[i:i+BATCH]
            logit, cache = model.forward(X[b], train=True)
            p = 1/(1+np.exp(-logit))
            model.adam(model.backward(cache, (p - y[b]) / len(b)))
        val_acc = float(np.mean((model.predict_proba(X[val_idx]) >= 0.5) == y[val_idx]))
        print(f"epoch {epoch+1} val_acc {val_acc:.4f}", flush=True)
        if val_acc > best[0]:
            best = (val_acc, {k: v.copy() for k, v in model.P.items()})
    model.P = best[1]
    out = Path(__file__).resolve().parent / "model_textcnn"; out.mkdir(exist_ok=True)
    np.savez_compressed(out/"textcnn_weights.npz", **model.P, vocab=np.array(json.dumps(vocab)))
    result = {"best_val_acc": round(best[0], 4), "vocab": len(vocab)}
    if args.test:
        test = pd.read_csv(args.test)[["text", "label"]]
        p = model.predict_proba(tokenize([clean(t) for t in test["text"].fillna("")], vocab))
        result["test_accuracy"] = round(float(np.mean((p >= 0.5) == test["label"].values)), 4)
    (out/"textcnn_metrics.json").write_text(json.dumps(result, indent=2))
    print(result)

if __name__ == "__main__":
    main()
