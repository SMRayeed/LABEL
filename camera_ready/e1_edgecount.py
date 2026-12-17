#!/usr/bin/env python3
"""E1. Is the within-drug gap an edge-count artifact? (Reviewer 3, point 1)

A drug carries about three times more contraindication edges than indication
edges in PrimeKG. The within-drug Mantel-Haenszel odds ratio cancels every
drug-level property, but not this one: inside one drug the two relations still
have different edge counts. Hetionet's treats/palliates control shows a
within-drug odds ratio as large as the main effect, so the control and the
main effect have to be put through the same edge-count adjustment.

For PrimeKG (Wikipedia, PubMed, both, whole FDA label) and for Hetionet
(Wikipedia) this script reports, with the same code:

  1. raw       within-drug Mantel-Haenszel OR, Robins-Breslow-Greenland CI
  2. adjusted  conditional logistic regression with one intercept per drug:
                   named ~ relation + log(edges of this drug in this relation)
               The relation term is the within-drug OR at EQUAL edge counts.
  3. pooled    logistic regression named ~ relation + log(edges), standard
               errors clustered by drug (the test already in dilution_test.py,
               now as an OR with an interval)
  4. matched   within-drug OR restricted to drugs whose two edge counts are
               within a factor of 1.5 of each other (confound removed by design)
  5. by ratio  within-drug OR in bands of the drug's edge-count ratio
  6. by bin    pooled OR inside edge-count bins (3-5, 6-12, 13+), with CIs
  7. power     smallest within-drug OR the Hetionet control (51 drugs) can
               detect at 80% power, by simulation on its own design
  8. corpus    prose vs. whole FDA label on the SAME facts of the SAME drugs.
               The ratio of the two within-drug ORs cannot come from edge
               counts, because the edges and their counts are identical in
               both corpora; only the text changes.

    python3 camera_ready/e1_edgecount.py

Writes results/camera_ready/e1_edgecount.{txt,json}, e1_forest.csv and
figures/e1_forest, figures/e1_ratio_bands.
"""
import math
import os
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cr_lib as L  # noqa: E402

PKG_EDGES = ["pkg_ind_d2d.csv", "pkg_con_d2dis.csv"]
HET_EDGES = ["het_all.csv"]
BINS = [(1, 2), (3, 5), (6, 12), (13, 10 ** 9)]
RATIO_BANDS = [(0, 1.0, "at most 1"), (1.0, 3.0, "1 to 3"), (3.0, 10.0, "3 to 10"),
               (10.0, 1e9, "over 10")]


def load(scored, tier_col, rel_a, rel_b, deg):
    rows = []
    for r in L.read_csv(scored):
        rel = r["relation"]
        if rel not in (rel_a, rel_b):
            continue
        try:
            t = int(r[tier_col])
        except (KeyError, ValueError, TypeError):
            continue
        d = deg.get((r["source"], rel), 0)
        rows.append({"src": r["source"], "rel": rel, "named": int(t <= 2), "deg": d})
    return rows


def analyse(rows, rel_a, rel_b, log):
    """rel_a is the relation expected to be named more (indication, treats)."""
    res = {}
    na = sum(r["rel"] == rel_a for r in rows)
    nb = sum(r["rel"] == rel_b for r in rows)
    if na == 0 or nb == 0:
        log("  no facts for one of the two relations; skipped")
        return None
    ka = sum(r["named"] for r in rows if r["rel"] == rel_a)
    kb = sum(r["named"] for r in rows if r["rel"] == rel_b)
    res["n_a"], res["n_b"] = na, nb
    res["rate_a"], res["rate_b"] = 100 * ka / na, 100 * kb / nb
    res["pooled_raw"] = L.woolf_or(ka, na - ka, kb, nb - kb)
    log(f"  {rel_a:<18}{res['rate_a']:6.2f}% named  (n={na:,})")
    log(f"  {rel_b:<18}{res['rate_b']:6.2f}% named  (n={nb:,})")
    log(f"  pooled OR, no stratification       {L.fmt_or(res['pooled_raw'])}  p={L.fmt_p(res['pooled_raw']['p'])}")

    # 1. within drug
    res["within_drug"] = L.mh(L.tables_by_drug(rows, rel_a, rel_b))
    log(f"  1. within-drug MH OR               {L.fmt_or(res['within_drug'])}  "
        f"p={L.fmt_p(res['within_drug']['p'])}  drugs={res['within_drug']['strata']}")

    # edge counts per drug
    dega, degb = {}, {}
    for r in rows:
        (dega if r["rel"] == rel_a else degb)[r["src"]] = r["deg"]
    both = [d for d in dega if d in degb and dega[d] > 0 and degb[d] > 0]
    ratio = {d: degb[d] / dega[d] for d in both}
    res["drugs_both"] = len(both)
    if both:
        rr = np.array([ratio[d] for d in both])
        res["ratio_median"] = float(np.median(rr))
        res["ratio_q"] = [float(x) for x in np.percentile(rr, [10, 25, 50, 75, 90])]
        res["share_ratio_le1"] = float(np.mean(rr <= 1.0))
        log(f"     edge-count ratio {rel_b}/{rel_a} per drug: median {res['ratio_median']:.2f}, "
            f"10th to 90th percentile {res['ratio_q'][0]:.2f} to {res['ratio_q'][4]:.2f}; "
            f"{100 * res['share_ratio_le1']:.1f}% of drugs at or below 1")

    # 2. conditional logit, drug fixed effects, relation + log edge count
    by = defaultdict(list)
    for r in rows:
        if r["deg"] > 0:
            by[r["src"]].append(r)
    strata, strata_rel = [], []
    for d, rs in by.items():
        if len({r["rel"] for r in rs}) < 2:
            continue
        X = [[1.0 if r["rel"] == rel_a else 0.0, math.log(r["deg"])] for r in rs]
        y = [r["named"] for r in rs]
        strata.append((np.array(X), np.array(y)))
        strata_rel.append((np.array(X)[:, :1], np.array(y)))
    fit0 = L.clogit_fit(strata_rel)
    fit = L.clogit_fit(strata)
    if fit0 is not None:
        res["clogit_raw"] = L.or_ci(fit0["beta"][0], fit0["se"][0])
        log(f"     conditional logit, relation only  {L.fmt_or(res['clogit_raw'])}  "
            f"(the same quantity as 1, as a check)")
    if fit is not None:
        res["clogit_adj"] = L.or_ci(fit["beta"][0], fit["se"][0])
        res["clogit_adj"]["informative_drugs"] = fit["strata"]
        res["clogit_logdeg"] = {"beta": float(fit["beta"][1]), "se": float(fit["se"][1]),
                                "p": L.norm_p(fit["beta"][1] / fit["se"][1])}
        log(f"  2. within-drug OR at equal edge counts {L.fmt_or(res['clogit_adj'])}  "
            f"p={L.fmt_p(res['clogit_adj']['p'])}  informative drugs={fit['strata']}")
        log(f"     log(edge count) coefficient      {fit['beta'][1]:+.3f} (se {fit['se'][1]:.3f}, "
            f"p={L.fmt_p(res['clogit_logdeg']['p'])})")

    # 3. pooled logistic with cluster-robust SE
    use = [r for r in rows if r["deg"] > 0]
    pf = None
    if len(use) >= 30:
        X = np.array([[1.0, 1.0 if r["rel"] == rel_a else 0.0, math.log(r["deg"])] for r in use])
        y = np.array([r["named"] for r in use])
        pf = L.logit_fit(X, y, cluster=[r["src"] for r in use])
    if pf is not None:
        res["pooled_adj"] = L.or_ci(pf["beta"][1], pf["se_robust"][1])
        res["pooled_adj"]["se_model"] = float(pf["se"][1])
        res["pooled_logdeg"] = {"beta": float(pf["beta"][2]), "se": float(pf["se_robust"][2]),
                                "p": L.norm_p(pf["beta"][2] / pf["se_robust"][2])}
        log(f"  3. pooled logistic + log(edges)     {L.fmt_or(res['pooled_adj'])}  "
            f"p={L.fmt_p(res['pooled_adj']['p'])}  (SE clustered by drug)")
        # smallest OR this adjusted test detects at 80% power, two-sided 5%
        res["pooled_adj"]["mde_or_80"] = math.exp(2.802 * pf["se_robust"][1])

    # 4. edge-count-matched drugs
    for name, lim in (("matched_1.5x", 1.5), ("matched_2x", 2.0)):
        keepd = {d for d in both if 1 / lim <= ratio[d] <= lim}
        res[name] = L.mh(L.tables_by_drug(rows, rel_a, rel_b, keep=lambda r: r["src"] in keepd))
        res[name]["drugs"] = len(keepd)
    log(f"  4. within-drug OR, edge counts within 1.5x {L.fmt_or(res['matched_1.5x'])}  "
        f"p={L.fmt_p(res['matched_1.5x']['p'])}  drugs={res['matched_1.5x']['drugs']}")
    log(f"     within-drug OR, edge counts within 2x   {L.fmt_or(res['matched_2x'])}  "
        f"p={L.fmt_p(res['matched_2x']['p'])}  drugs={res['matched_2x']['drugs']}")

    # 5. bands of the edge-count ratio
    res["ratio_bands"] = []
    log(f"  5. within-drug OR by the drug's edge-count ratio ({rel_b} / {rel_a})")
    for lo, hi, lab in RATIO_BANDS:
        keepd = {d for d in both if lo < ratio[d] <= hi} if lo > 0 else \
                {d for d in both if ratio[d] <= hi}
        sub = [r for r in rows if r["src"] in keepd]
        m = L.mh(L.tables_by_drug(sub, rel_a, rel_b))
        a_n = sum(r["rel"] == rel_a for r in sub)
        b_n = sum(r["rel"] == rel_b for r in sub)
        a_k = sum(r["named"] for r in sub if r["rel"] == rel_a)
        b_k = sum(r["named"] for r in sub if r["rel"] == rel_b)
        m.update({"band": lab, "drugs": len(keepd),
                  "rate_a": 100 * a_k / a_n if a_n else float("nan"),
                  "rate_b": 100 * b_k / b_n if b_n else float("nan")})
        res["ratio_bands"].append(m)
        log(f"       ratio {lab:<10} drugs={len(keepd):>4}  {rel_a} {m['rate_a']:5.1f}%  "
            f"{rel_b} {m['rate_b']:5.1f}%  OR {L.fmt_or(m)}  p={L.fmt_p(m['p'])}")

    # 6. edge-count bins (pooled within bin)
    res["bins"] = []
    log("  6. pooled OR inside edge-count bins (edges of that drug in that relation)")
    for lo, hi in BINS:
        sel = [r for r in rows if lo <= r["deg"] <= hi]
        a_n = sum(r["rel"] == rel_a for r in sel)
        b_n = sum(r["rel"] == rel_b for r in sel)
        if a_n < 15 or b_n < 15:
            continue
        a_k = sum(r["named"] for r in sel if r["rel"] == rel_a)
        b_k = sum(r["named"] for r in sel if r["rel"] == rel_b)
        w = L.woolf_or(a_k, a_n - a_k, b_k, b_n - b_k)
        lab = f"{lo} to {hi}" if hi < 10 ** 9 else f"{lo}+"
        w.update({"bin": lab, "n_a": a_n, "n_b": b_n, "rate_a": 100 * a_k / a_n,
                  "rate_b": 100 * b_k / b_n})
        res["bins"].append(w)
        log(f"       {lab:<8} {rel_a} {w['rate_a']:5.1f}% (n={a_n})  {rel_b} {w['rate_b']:5.1f}% "
            f"(n={b_n})  OR {L.fmt_or(w)}  p={L.fmt_p(w['p'])}")
    return res


def power_sim(rows, rel_a, rel_b, grid, sims=4000, seed=0):
    """Power of the within-drug CMH test on this exact design.

    Each drug keeps its own number of edges per relation and its own overall
    naming rate (shrunk a little toward the pooled rate so no drug sits at 0
    or 1). A true within-drug odds ratio theta is imposed symmetrically on the
    logit scale and named/not-named outcomes are redrawn."""
    rng = np.random.default_rng(seed)
    tabs = [t for t in L.tables_by_drug(rows, rel_a, rel_b)
            if (t[0] + t[1]) > 0 and (t[2] + t[3]) > 0]
    na = np.array([t[0] + t[1] for t in tabs], float)
    nb = np.array([t[2] + t[3] for t in tabs], float)
    k = np.array([t[0] + t[2] for t in tabs], float)
    pbar = k.sum() / (na + nb).sum()
    p0 = (k + 2 * pbar) / (na + nb + 2)
    lo0 = np.log(p0 / (1 - p0))
    out = []
    for theta in grid:
        h = 0.5 * math.log(theta)
        pa = 1 / (1 + np.exp(-(lo0 + h)))
        pb = 1 / (1 + np.exp(-(lo0 - h)))
        A = rng.binomial(na.astype(int), pa, size=(sims, len(tabs))).astype(float)
        C = rng.binomial(nb.astype(int), pb, size=(sims, len(tabs))).astype(float)
        B, D = na - A, nb - C
        n = na + nb
        cn = (A - (A + B) * (A + C) / n).sum(axis=1)
        cd = ((A + B) * (C + D) * (A + C) * (B + D) / (n * n * (n - 1))).sum(axis=1)
        chi = (np.abs(cn) - 0.5) ** 2 / np.maximum(cd, 1e-12)
        out.append({"theta": float(theta), "power": float(np.mean(chi > 3.841459))})
    return out, len(tabs)


def corpus_contrast(prose_file, prose_col, label_file, deg, log, B=5000, seed=0):
    """Ratio of within-drug odds ratios, prose / label, on identical facts."""
    lab = {r["id"]: int(r["tier"]) <= 2 for r in L.read_csv(label_file)
           if r["relation"] in ("indication", "contraindication")}
    facts = []
    for r in L.read_csv(prose_file):
        if r["id"] in lab and r["relation"] in ("indication", "contraindication"):
            facts.append({"src": r["source"], "rel": r["relation"],
                          "prose": int(int(r[prose_col]) <= 2), "label": int(lab[r["id"]]),
                          "deg": deg.get((r["source"], r["relation"]), 0)})
    drugs = list(dict.fromkeys(f["src"] for f in facts))
    idx = {d: i for i, d in enumerate(drugs)}
    T = np.zeros((2, len(drugs), 4))                 # corpus, drug, (A, B, C, D)
    for f in facts:
        for c, key in enumerate(("prose", "label")):
            col = (0 if f[key] else 1) + (0 if f["rel"] == "indication" else 2)
            T[c, idx[f["src"]], col] += 1
    n = T.sum(axis=2)
    r_ = T[:, :, 0] * T[:, :, 3] / np.maximum(n, 1)
    s_ = T[:, :, 1] * T[:, :, 2] / np.maximum(n, 1)
    or_p, or_l = r_[0].sum() / s_[0].sum(), r_[1].sum() / s_[1].sum()
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(drugs), (B, len(drugs)))
    bp = r_[0][pick].sum(axis=1) / s_[0][pick].sum(axis=1)
    bl = r_[1][pick].sum(axis=1) / s_[1][pick].sum(axis=1)
    ror = np.log(bp / bl)
    lo, hi = np.exp(np.percentile(ror, [2.5, 97.5]))
    p = min(1.0, 2 * min(np.mean(ror <= 0), np.mean(ror >= 0)) + 1.0 / B)
    out = {"drugs": len(drugs), "facts": len(facts), "or_prose": float(or_p),
           "or_label": float(or_l),
           "ror": {"or": float(or_p / or_l), "lo": float(lo), "hi": float(hi), "p": float(p)}}
    # the same contrast as an interaction in a conditional logit with drug
    # intercepts and log(edge count); each fact appears once per corpus
    by = defaultdict(list)
    for f in facts:
        if f["deg"] > 0:
            by[f["src"]].append(f)
    strata = []
    for d, fs in by.items():
        X, y = [], []
        for f in fs:
            ind = 1.0 if f["rel"] == "indication" else 0.0
            for is_prose, key in ((1.0, "prose"), (0.0, "label")):
                X.append([ind, is_prose, ind * is_prose, math.log(f["deg"])])
                y.append(f[key])
        strata.append((np.array(X), np.array(y)))
    fit = L.clogit_fit(strata)
    if fit is not None:
        out["interaction_clogit"] = L.or_ci(fit["beta"][2], fit["se"][2])
    # paired view: facts named by exactly one of the two corpora
    for rel in ("indication", "contraindication"):
        fs = [f for f in facts if f["rel"] == rel]
        only_p = sum(f["prose"] and not f["label"] for f in fs)
        only_l = sum(f["label"] and not f["prose"] for f in fs)
        out[f"discordant_{rel}"] = {"n": len(fs), "prose_only": only_p, "label_only": only_l,
                                    "p_mcnemar": L.mcnemar_exact(only_p, only_l)}
    log(f"  drugs {out['drugs']}, facts {out['facts']}: within-drug OR prose {or_p:.2f}, "
        f"label {or_l:.2f}")
    log(f"  ratio of odds ratios, prose / label  {L.fmt_or(out['ror'])}  p={L.fmt_p(p)} "
        f"(bootstrap over drugs, {B:,} draws; smallest possible p {1.0 / B:g})")
    if "interaction_clogit" in out:
        log(f"  relation x corpus interaction, conditional logit with log(edges)  "
            f"{L.fmt_or(out['interaction_clogit'])}  p={L.fmt_p(out['interaction_clogit']['p'])}")
    for rel in ("indication", "contraindication"):
        d = out[f"discordant_{rel}"]
        log(f"  {rel:<17} named by prose only {d['prose_only']:>4}, by label only "
            f"{d['label_only']:>4} of {d['n']:,}  (McNemar p={L.fmt_p(d['p_mcnemar'])})")
    return out


def forest(plt, entries):
    """entries: list of (group label, row label, dict(or, lo, hi), kind)."""
    fig, ax = plt.subplots(figsize=(7.2, 0.24 * len(entries) + 1.2))
    fig.subplots_adjust(left=0.27, right=0.79, top=0.90, bottom=0.11)
    ys, labels, y = [], [], 0
    last_group = None
    marks = {"raw": ("o", L.C_GREY, "Within drug"),
             "adj": ("s", L.C_IND, "Within drug, equal edge counts"),
             "matched": ("D", L.C_CON, "Drugs with edge counts within 1.5x"),
             "ror": ("^", "#222222", "Ratio of odds ratios")}
    seen = set()
    group_y = []
    for grp, lab, d, kind in entries:
        if grp != last_group:
            y -= 0.6 if last_group is not None else 0
            group_y.append((y + 0.75, grp))
            last_group = grp
        m, c, name = marks[kind]
        if d and d.get("or") == d.get("or"):
            ax.plot([d["lo"], d["hi"]], [y, y], color=c, lw=1.2, solid_capstyle="butt")
            ax.plot([d["or"]], [y], m, color=c, ms=5, mec="white", mew=0.6,
                    label=name if kind not in seen else None)
            seen.add(kind)
            ax.text(1.02, y, f"{d['or']:.2f} [{d['lo']:.2f}, {d['hi']:.2f}]",
                    transform=ax.get_yaxis_transform(), va="center", ha="left", fontsize=7.5)
        ys.append(y)
        labels.append(lab)
        y -= 1
    ax.axvline(1.0, color="#333333", lw=0.8, ls=(0, (4, 3)))
    ax.set_xscale("log")
    ax.set_yticks(ys)
    ax.set_yticklabels(labels)
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    xs = [0.5, 1, 2, 4, 8]
    ax.set_xticks(xs)
    ax.set_xticklabels([str(x) for x in xs])
    ax.xaxis.set_minor_locator(plt.NullLocator())
    for gy, g in group_y:
        ax.text(-0.50, gy, g, transform=ax.get_yaxis_transform(), ha="left", va="center",
                fontsize=9, fontweight="bold")
    ax.set_ylim(min(ys) - 0.7, max(ys) + 1.3)
    ax.set_xlabel("Odds ratio, first relation named vs. second (log scale)")
    ax.text(1.02, max(ys) + 0.95, "OR [95% CI]", transform=ax.get_yaxis_transform(),
            ha="left", va="center", fontsize=7.5, color=L.C_GREY)
    ax.legend(loc="lower left", bbox_to_anchor=(-0.50, 1.0), ncol=4, handletextpad=0.2,
              columnspacing=0.8, borderaxespad=0)
    return fig


def ratio_fig(plt, pk, het):
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.5))
    for ax, (title, res, ra, rb) in zip(axes, (
            ("PrimeKG, Wikipedia + PubMed", pk, "Indication", "Contraindication"),
            ("Hetionet, Wikipedia", het, "Treats", "Palliates"))):
        bands = [b for b in res["ratio_bands"] if b["drugs"] > 0]
        x = np.arange(len(bands))
        ax.bar(x - 0.19, [b["rate_a"] for b in bands], 0.36, color=L.C_IND, label=ra)
        ax.bar(x + 0.19, [b["rate_b"] for b in bands], 0.36, color=L.C_CON, hatch="///",
               edgecolor="white", linewidth=0, label=rb)
        for i, b in enumerate(bands):
            top = max(b["rate_a"], b["rate_b"])
            if b["or"] == b["or"]:
                ax.text(i, top + 3, f"OR {b['or']:.2f}", ha="center", va="bottom", fontsize=7.5,
                        style="italic", color=L.C_GREY)
        ax.set_xticks(x)
        ax.set_xticklabels([f"{b['band']}\n{b['drugs']} drugs" for b in bands])
        ax.set_title(title)
        ax.set_xlabel(f"Edges per drug, {rb.lower()} / {ra.lower()}")
        ax.yaxis.grid(True, color="#DDDDDD", lw=0.6)
        ax.set_axisbelow(True)
        ax.legend(loc="upper left", handlelength=1.2, borderaxespad=0.2)
        ax.margins(x=0.06)
        ymax = max(max(b["rate_a"], b["rate_b"]) for b in bands)
        ax.set_ylim(0, min(100.0, ymax * 1.6))
    axes[0].set_ylabel("Facts named in text (%)")
    fig.subplots_adjust(wspace=0.16)
    return fig


def main():
    out = L.out_dir()
    log = L.Tee(os.path.join(out, "e1_edgecount.txt"))
    deg_p = L.degrees(PKG_EDGES)
    deg_h = L.degrees(HET_EDGES)
    n_ind = sum(v for (s, r), v in deg_p.items() if r == "indication")
    n_con = sum(v for (s, r), v in deg_p.items() if r == "contraindication")
    n_t = sum(v for (s, r), v in deg_h.items() if r == "treats")
    n_pl = sum(v for (s, r), v in deg_h.items() if r == "palliates")
    log("E1. EDGE-COUNT CONFOUND AND THE HETIONET CONTROL")
    log(f"PrimeKG edges: indication {n_ind:,}, contraindication {n_con:,} "
        f"(ratio {n_con / n_ind:.2f})")
    log(f"Hetionet edges: treats {n_t:,}, palliates {n_pl:,} (ratio {n_pl / n_t:.2f})")
    log("Odds ratios are oriented as indication / contraindication and treats / palliates.")

    specs = [
        ("PrimeKG", "Wikipedia", "me_bal_union.csv", "tier_wiki", "indication", "contraindication", deg_p),
        ("PrimeKG", "PubMed abstracts", "me_bal_union.csv", "tier_second", "indication", "contraindication", deg_p),
        ("PrimeKG", "Wikipedia + PubMed", "me_bal_union.csv", "tier_union", "indication", "contraindication", deg_p),
        ("PrimeKG", "FDA label, whole", "me_label_any.csv", "tier", "indication", "contraindication", deg_p),
        ("PrimeKG", "FDA label, own section", "me_label_own.csv", "tier", "indication", "contraindication", deg_p),
        ("Hetionet", "Wikipedia", "het_edges.csv", "tier", "treats", "palliates", deg_h),
    ]
    results, cache_rows = {}, {}
    for graph, corpus, f, col, ra, rb, deg in specs:
        if L.find(f, required=False) is None:
            log(f"\n[{graph}, {corpus}] skipped: {f} not found")
            continue
        rows = load(f, col, ra, rb, deg)
        log("\n" + "=" * 78)
        log(f"{graph}, {corpus}   ({ra} vs {rb}; {f}, column {col})")
        log("=" * 78)
        key = f"{graph}|{corpus}"
        one = analyse(rows, ra, rb, log)
        if one is None:
            continue
        results[key] = one
        results[key].update({"graph": graph, "corpus": corpus, "rel_a": ra, "rel_b": rb})
        cache_rows[key] = rows

    # 7. power of the control
    log("\n" + "=" * 78)
    log("7. POWER OF THE WITHIN-DRUG TEST (simulation on each design, 4,000 draws per OR)")
    log("=" * 78)
    grid = [1.0, 1.25, 1.5, 1.75, 2.0, 2.19, 2.5, 3.0, 3.5, 4.0, 5.0]
    for key in ("Hetionet|Wikipedia", "PrimeKG|Wikipedia + PubMed"):
        if key not in cache_rows:
            continue
        r = results[key]
        pw, k = power_sim(cache_rows[key], r["rel_a"], r["rel_b"], grid)
        r["power"] = pw
        if k < 2:
            continue
        mde = next((x["theta"] for x in pw if x["power"] >= 0.8), None)
        r["mde_or_80"] = mde
        log(f"  {key.replace('|', ', ')}: {k} drugs")
        log("    true OR   " + "  ".join(f"{x['theta']:>5.2f}" for x in pw))
        log("    power     " + "  ".join(f"{x['power']:>5.2f}" for x in pw))
        log(f"    false-positive rate at OR 1.00: {pw[0]['power']:.3f}")
        log(f"    smallest OR on this grid with at least 80% power: {mde}")
        if "pooled_adj" in r:
            log(f"    edge-count-adjusted pooled test: smallest OR detectable at 80% power "
                f"{r['pooled_adj']['mde_or_80']:.2f} (from its clustered SE)")

    # 8. prose vs label on identical facts
    log("\n" + "=" * 78)
    log("8. PROSE VS. WHOLE FDA LABEL ON THE SAME FACTS (edge counts identical by design)")
    log("=" * 78)
    contrasts = {}
    if L.find("me_label_any.csv", required=False):
        for corpus, col in (("Wikipedia", "tier_wiki"), ("PubMed abstracts", "tier_second"),
                            ("Wikipedia + PubMed", "tier_union")):
            log(f"\n  {corpus} vs. whole label")
            contrasts[corpus] = corpus_contrast("me_bal_union.csv", col, "me_label_any.csv",
                                                deg_p, log)
    results["corpus_contrast"] = contrasts

    # forest table + figure
    entries, table = [], []
    for key, r in results.items():
        if key == "corpus_contrast" or r["corpus"] == "FDA label, own section":
            continue
        grp = f"{r['graph']}: {r['rel_a']} vs. {r['rel_b']}"
        for kind, field in (("raw", "within_drug"), ("adj", "clogit_adj"),
                            ("matched", "matched_1.5x")):
            d = r.get(field)
            entries.append((grp, r["corpus"] if kind == "raw" else "", d, kind))
            if d:
                table.append({"graph": r["graph"], "corpus": r["corpus"], "estimate": field,
                              "or": round(d["or"], 3) if d["or"] == d["or"] else "",
                              "lo": round(d["lo"], 3) if d["lo"] == d["lo"] else "",
                              "hi": round(d["hi"], 3) if d["hi"] == d["hi"] else "",
                              "p": d.get("p", ""), "drugs": d.get("strata", d.get("informative_drugs", ""))})
    for corpus, c in contrasts.items():
        entries.append(("Prose vs. FDA label, same facts", corpus, c["ror"], "ror"))
        table.append({"graph": "PrimeKG", "corpus": f"{corpus} / whole label",
                      "estimate": "ratio_of_odds_ratios", "or": round(c["ror"]["or"], 3),
                      "lo": round(c["ror"]["lo"], 3), "hi": round(c["ror"]["hi"], 3),
                      "p": c["ror"]["p"], "drugs": c["drugs"]})
    L.write_csv(os.path.join(out, "e1_forest.csv"), table)
    L.write_json(os.path.join(out, "e1_edgecount.json"), results)

    plt = L.style()
    fig = forest(plt, entries)
    L.save(fig, "e1_forest")
    plt.close(fig)
    if all(k in results and any(b["drugs"] for b in results[k]["ratio_bands"])
           for k in ("PrimeKG|Wikipedia + PubMed", "Hetionet|Wikipedia")):
        fig = ratio_fig(plt, results["PrimeKG|Wikipedia + PubMed"], results["Hetionet|Wikipedia"])
        L.save(fig, "e1_ratio_bands")
        plt.close(fig)
    log(f"\nwrote {os.path.relpath(out, L.ROOT)}/e1_edgecount.json, e1_forest.csv, "
        f"figures/e1_forest, figures/e1_ratio_bands")
    log.close()
    return results


if __name__ == "__main__":
    main()
