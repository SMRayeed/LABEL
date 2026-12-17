#!/usr/bin/env python3
"""Shared helpers for the camera-ready experiments (E1 to E5).

Needs Python 3.9+, numpy and matplotlib (both are in the pipeline's
environment). No scipy, no statsmodels.
"""
import csv
import json
import math
import os
import sys
from collections import defaultdict

import numpy as np

csv.field_size_limit(min(2**31 - 1, sys.maxsize))

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# Colors and labels follow the figures already in the paper.
C_IND = "#2A78D6"
C_CON = "#EC6A37"
C_OFF = "#1BB07A"
C_GREY = "#6B6B6B"
REL_COLOR = {"indication": C_IND, "contraindication": C_CON, "off-label use": C_OFF,
             "treats": C_IND, "palliates": C_CON}


# ------------------------------------------------------------------ files
def work_dir():
    return os.environ.get("CR_WORK") or os.environ.get("WORK") or os.path.join(ROOT, "work")


def out_dir():
    d = os.environ.get("CR_OUT") or os.path.join(ROOT, "results", "camera_ready")
    os.makedirs(os.path.join(d, "figures"), exist_ok=True)
    return d


def search_dirs():
    return [work_dir(), os.path.join(ROOT, "results", "csv"),
            os.path.join(ROOT, "derived_data", "primekg"),
            os.path.join(ROOT, "derived_data", "hetionet"),
            os.path.join(ROOT, "results")]


def find(name, required=True):
    """A per-edge file from work/ when the full run is on disk, otherwise the
    copy shipped in results/csv or derived_data."""
    for d in search_dirs():
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.path.getsize(p) > 0:
            return p
    if required:
        sys.exit(f"missing input: {name}\n  looked in: " + ", ".join(search_dirs()))
    return None


def read_csv(name, required=True):
    p = name if os.path.isabs(name) else find(name, required)
    if p is None:
        return []
    with open(p, newline="", encoding="utf-8", errors="replace") as fh:
        return list(csv.DictReader(fh))


def write_csv(path, rows, fields=None):
    if not rows:
        return
    fields = fields or list(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def write_json(path, obj):
    def clean(o):
        if isinstance(o, dict):
            return {str(k): clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [clean(v) for v in o]
        if isinstance(o, (np.floating, float)):
            return None if (math.isnan(float(o)) or math.isinf(float(o))) else float(o)
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, np.bool_):
            return bool(o)
        return o
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(clean(obj), fh, indent=2)


class Tee:
    """print() to the screen and to a log file."""

    def __init__(self, path):
        self.fh = open(path, "w", encoding="utf-8")

    def __call__(self, *a):
        s = " ".join(str(x) for x in a)
        print(s)
        self.fh.write(s + "\n")
        self.fh.flush()

    def close(self):
        self.fh.close()


def degrees(edge_files, col_source="x_name", col_relation="display_relation"):
    """(drug, relation) -> number of edges in the full graph files."""
    deg = defaultdict(int)
    for f in edge_files:
        for r in read_csv(f):
            s, rel = (r.get(col_source) or "").strip(), (r.get(col_relation) or "").strip()
            if s and rel:
                deg[(s, rel)] += 1
    return deg


# ------------------------------------------------------------------ basics
def norm_p(z):
    return math.erfc(abs(z) / math.sqrt(2.0)) if z == z else float("nan")


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"),) * 3
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return 100 * p, 100 * max(0.0, c - h), 100 * min(1.0, c + h)


def woolf_or(a, b, c, d):
    """Odds ratio of a 2x2 table with a Haldane correction when a cell is 0."""
    if min(a, b, c, d) == 0:
        a, b, c, d = a + 0.5, b + 0.5, c + 0.5, d + 0.5
    lor = math.log(a * d / (b * c))
    se = math.sqrt(1 / a + 1 / b + 1 / c + 1 / d)
    return {"or": math.exp(lor), "lo": math.exp(lor - 1.96 * se),
            "hi": math.exp(lor + 1.96 * se), "p": norm_p(lor / se)}


def mh(tables):
    """Mantel-Haenszel odds ratio over 2x2 tables (A, B, C, D) =
    (a named, a not named, b named, b not named), one table per drug.
    Robins-Breslow-Greenland 95% interval and the CMH test with continuity
    correction, as in scripts/mh_rbg.py."""
    R = S = PR = PSQR = QS = cn = cd = 0.0
    k = 0
    for A, B, C, D in tables:
        n = A + B + C + D
        if (A + B) == 0 or (C + D) == 0 or n < 2:
            continue
        k += 1
        r_, s_ = A * D / n, B * C / n
        P, Q = (A + D) / n, (B + C) / n
        R += r_
        S += s_
        PR += P * r_
        PSQR += P * s_ + Q * r_
        QS += Q * s_
        cn += A - (A + B) * (A + C) / n
        cd += (A + B) * (C + D) * (A + C) * (B + D) / (n * n * (n - 1))
    out = {"strata": k, "or": float("nan"), "lo": float("nan"), "hi": float("nan"),
           "p": float("nan")}
    if k == 0 or R <= 0 or S <= 0 or cd <= 0:
        return out
    orm = R / S
    se = math.sqrt(PR / (2 * R * R) + PSQR / (2 * R * S) + QS / (2 * S * S))
    chi = (abs(cn) - 0.5) ** 2 / cd
    out.update({"or": orm, "lo": math.exp(math.log(orm) - 1.96 * se),
                "hi": math.exp(math.log(orm) + 1.96 * se),
                "p": math.erfc(math.sqrt(chi / 2.0)), "se_log": se})
    return out


def tables_by_drug(rows, rel_a, rel_b, keep=None):
    """rows: dicts with src, rel, named. Returns one (A, B, C, D) per drug."""
    by = defaultdict(lambda: [0, 0, 0, 0])
    for r in rows:
        if keep is not None and not keep(r):
            continue
        t = by[r["src"]]
        if r["rel"] == rel_a:
            t[0 if r["named"] else 1] += 1
        elif r["rel"] == rel_b:
            t[2 if r["named"] else 3] += 1
    return [tuple(v) for v in by.values()]


# ------------------------------------------------------------------ logistic
def logit_fit(X, y, cluster=None, iters=100, tol=1e-10):
    """Logistic regression by Newton steps. Returns coefficients, model
    standard errors and, when `cluster` is given, cluster-robust (sandwich)
    standard errors with the G/(G-1) correction."""
    X = np.asarray(X, float)
    y = np.asarray(y, float)
    n, p = X.shape
    b = np.zeros(p)
    for _ in range(iters):
        eta = np.clip(X @ b, -30, 30)
        mu = 1 / (1 + np.exp(-eta))
        w = np.maximum(mu * (1 - mu), 1e-10)
        H = X.T @ (X * w[:, None])
        g = X.T @ (y - mu)
        try:
            step = np.linalg.solve(H, g)
        except np.linalg.LinAlgError:
            return None
        b = b + step
        if np.max(np.abs(step)) < tol:
            break
    eta = np.clip(X @ b, -30, 30)
    mu = 1 / (1 + np.exp(-eta))
    w = np.maximum(mu * (1 - mu), 1e-10)
    Hinv = np.linalg.inv(X.T @ (X * w[:, None]))
    se = np.sqrt(np.diag(Hinv))
    out = {"beta": b, "se": se, "se_robust": None, "n": n}
    if cluster is not None:
        ids = {c: i for i, c in enumerate(dict.fromkeys(cluster))}
        G = len(ids)
        score = np.zeros((G, p))
        resid = (y - mu)[:, None] * X
        for i, c in enumerate(cluster):
            score[ids[c]] += resid[i]
        meat = score.T @ score
        V = Hinv @ meat @ Hinv * (G / (G - 1.0))
        out["se_robust"] = np.sqrt(np.diag(V))
        out["clusters"] = G
    return out


def _esp(w, k):
    """Elementary symmetric polynomials e_0..e_k of the values in w."""
    E = np.zeros(k + 1)
    E[0] = 1.0
    for x in w:
        for j in range(k, 0, -1):
            E[j] += x * E[j - 1]
    return E


def clogit_fit(strata, iters=60, tol=1e-9):
    """Conditional (fixed-effects) logistic regression.

    strata: list of (X, y) with X an (n_s, p) array and y a 0/1 vector. Each
    stratum (drug) gets its own intercept, which the conditional likelihood
    removes, so every drug-level property cancels. Strata where y is all 0 or
    all 1 carry no information and are dropped.
    """
    use = []
    for X, y in strata:
        X = np.asarray(X, float)
        y = np.asarray(y, int)
        k = int(y.sum())
        if 0 < k < len(y):
            use.append((X - X.mean(axis=0), y, k))
    if not use:
        return None
    p = use[0][0].shape[1]

    def ll_grad(b):
        ll = 0.0
        g = np.zeros(p)
        for X, y, k in use:
            eta = X @ b
            eta = eta - eta.mean()
            w = np.exp(np.clip(eta, -30, 30))
            E = _esp(w, k)
            ll += eta[y == 1].sum() - math.log(E[k])
            # P(i is a case | k cases) = w_i * e_{k-1}(w without i) / e_k(w)
            pr = np.empty(len(w))
            for i in range(len(w)):
                Ei = _esp(np.delete(w, i), k - 1)
                pr[i] = w[i] * Ei[k - 1] / E[k]
            g += X.T @ (y - pr)
        return ll, g

    def hessian(b, h=1e-5):
        H = np.zeros((p, p))
        for j in range(p):
            e = np.zeros(p)
            e[j] = h
            H[:, j] = (ll_grad(b + e)[1] - ll_grad(b - e)[1]) / (2 * h)
        return (H + H.T) / 2

    b = np.zeros(p)
    ll, g = ll_grad(b)
    for _ in range(iters):
        H = hessian(b)
        try:
            step = np.linalg.solve(-H, g)
        except np.linalg.LinAlgError:
            return None
        t = 1.0
        while t > 1e-4:                      # step halving keeps the ascent monotone
            ll2, g2 = ll_grad(b + t * step)
            if ll2 >= ll - 1e-12:
                break
            t /= 2
        b, ll, g = b + t * step, ll2, g2
        if np.max(np.abs(t * step)) < tol:
            break
    try:
        V = np.linalg.inv(-hessian(b))
    except np.linalg.LinAlgError:
        return None
    return {"beta": b, "se": np.sqrt(np.maximum(np.diag(V), 0)), "ll": ll,
            "strata": len(use), "n": int(sum(len(y) for _, y, _ in use))}


def or_ci(beta, se, sign=1.0):
    """exp(sign * beta) with a Wald 95% interval and p."""
    b = sign * beta
    return {"or": math.exp(b), "lo": math.exp(b - 1.96 * se),
            "hi": math.exp(b + 1.96 * se), "p": norm_p(beta / se) if se > 0 else float("nan")}


# ------------------------------------------------------------------ resampling
def cluster_boot(by_cluster, stat, B=5000, seed=0):
    """Bootstrap over clusters. by_cluster: list of per-cluster payloads;
    stat(list_of_payloads) -> float. Returns (lo, hi)."""
    rng = np.random.default_rng(seed)
    G = len(by_cluster)
    vals = np.empty(B)
    for b in range(B):
        idx = rng.integers(0, G, G)
        vals[b] = stat([by_cluster[i] for i in idx])
    vals = vals[~np.isnan(vals)]
    return float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))


def mean_diff_cluster(diffs, clusters, B=10000, seed=0):
    """Mean of paired differences with a cluster bootstrap 95% CI and a
    cluster sign-flip permutation p-value (two-sided)."""
    diffs = np.asarray(diffs, float)
    if len(diffs) == 0:
        nan = float("nan")
        return {"est": nan, "lo": nan, "hi": nan, "p": nan, "n": 0, "clusters": 0}
    ids = {c: i for i, c in enumerate(dict.fromkeys(clusters))}
    G = len(ids)
    s = np.zeros(G)
    m = np.zeros(G)
    for d, c in zip(diffs, clusters):
        s[ids[c]] += d
        m[ids[c]] += 1
    est = s.sum() / m.sum()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, G, (B, G))
    boot = s[idx].sum(axis=1) / m[idx].sum(axis=1)
    lo, hi = np.percentile(boot, [2.5, 97.5])
    signs = rng.choice([-1.0, 1.0], size=(B, G))
    perm = (signs * s).sum(axis=1)
    p = (np.sum(np.abs(perm) >= abs(s.sum()) - 1e-12) + 1) / (B + 1)
    return {"est": float(est), "lo": float(lo), "hi": float(hi), "p": float(p),
            "n": int(m.sum()), "clusters": G}


def mcnemar_exact(b, c):
    """Two-sided exact McNemar p from the discordant counts."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(0, k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


# ------------------------------------------------------------------ figures
def style():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({
        "font.family": "serif",
        "font.serif": ["Times New Roman", "Nimbus Roman", "Liberation Serif",
                       "TeX Gyre Termes", "DejaVu Serif"],
        "mathtext.fontset": "stix",
        "font.size": 9, "axes.titlesize": 9, "axes.labelsize": 9,
        "legend.fontsize": 8, "xtick.labelsize": 7.5, "ytick.labelsize": 7.5,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.titlelocation": "left", "axes.titleweight": "regular",
        "xtick.direction": "out", "ytick.direction": "out",
        "legend.frameon": False, "axes.linewidth": 0.8,
        "savefig.dpi": 400, "savefig.bbox": "tight", "pdf.fonttype": 42,
        "ps.fonttype": 42, "figure.dpi": 150,
    })
    return plt


def save(fig, name):
    """Write results/camera_ready/figures/<name>.<fmt> for each format in
    CR_FIG_FORMATS (default "png pdf": PNG to look at, PDF for LaTeX)."""
    d = os.path.join(out_dir(), "figures")
    fmts = (os.environ.get("CR_FIG_FORMATS") or "png pdf").split()
    for f in fmts:
        fig.savefig(os.path.join(d, f"{name}.{f}"))
    return os.path.join(d, f"{name}.{fmts[0]}")


def fmt_p(p):
    if p != p:
        return "n/a"
    if p < 1e-4:
        return f"{p:.1e}"
    return f"{p:.4f}" if p < 0.01 else f"{p:.3f}"


def fmt_or(d):
    if not d or d.get("or") != d.get("or"):
        return "n/a"
    return f"{d['or']:.2f} [{d['lo']:.2f}, {d['hi']:.2f}]"
