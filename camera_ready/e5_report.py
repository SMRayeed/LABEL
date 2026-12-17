#!/usr/bin/env python3
"""E5 report. Does OLMo-2's pre-training data carry the same asymmetry, and does
exposure in that data account for what OLMo-2 answers correctly?

Inputs
  e5_pretrain_counts.csv            from e5_pretrain_counts.py (infini-gram)
  e5_probe_<OLMo-2 tag>.csv         closed-book five-option probe on the
                                    drug-matched sample (e3_probe_templates.py)
  abstain_<OLMo-2 tag>_clean.csv    the paper's harder questions, closed book
  me_bal_union.csv                  Wikipedia / PubMed naming of the same facts

Reports
  1. Share of facts whose drug and disease co-occur in the pre-training data,
     per relation, with the within-drug odds ratio (raw and at equal edge
     counts), the same estimators as E1.
  2. OLMo-2 accuracy by co-occurrence band and relation.
  3. Logistic regressions of a correct answer on the relation, before and after
     adding log(1 + co-occurrences) and the two name frequencies, with standard
     errors clustered by drug. The change in the relation coefficient is the
     part of the indication/contraindication accuracy gap that exposure in the
     pre-training data accounts for.

    python3 camera_ready/e5_report.py

Writes results/camera_ready/e5_pretraining.{txt,json} and figures/e5_pretraining.
"""
import glob
import math
import os
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cr_lib as L  # noqa: E402

RELS = ("indication", "contraindication")
BANDS = [(0, 0, "0"), (1, 9, "1 to 9"), (10, 99, "10 to 99"), (100, 999, "100 to 999"),
         (1000, 10 ** 12, "1,000+")]


def band_of(c):
    for i, (lo, hi, _l) in enumerate(BANDS):
        if lo <= c <= hi:
            return i
    return len(BANDS) - 1


def main():
    out = L.out_dir()
    log = L.Tee(os.path.join(out, "e5_pretraining.txt"))
    log("E5. OLMo-2 PRE-TRAINING DATA (olmo-mix-1124, via infini-gram)")
    counts = [r for r in L.read_csv("e5_pretrain_counts.csv", required=False) if r["n_cooc"] != ""]
    if not counts:
        log("E5 has no counts yet (e5_pretrain_counts.csv). Run: bash camera_ready/run.sh e5")
        log.close()
        return None
    deg = L.degrees(["pkg_ind_d2d.csv", "pkg_con_d2dis.csv"])
    fact = {}
    for r in counts:
        fact[(r["relation"], r["source"], r["target"])] = {
            "id": r["id"], "rel": r["relation"], "src": r["source"], "cooc": int(r["n_cooc"]),
            "n_drug": int(r["n_drug"] or 0), "n_dis": int(r["n_disease"] or 0),
            "approx": int(r["cooc_approx"] or 0),
            "deg": deg.get((r["source"], r["relation"]), 0)}
    F = list(fact.values())
    res = {"index": counts[0].get("index", ""), "window": counts[0].get("window", ""),
           "n_facts": len(F), "n_approx": sum(f["approx"] for f in F)}
    log(f"index {res['index']}, co-occurrence window {res['window']} tokens; {len(F):,} facts, "
        f"{res['n_approx']} co-occurrence counts estimated by the API from a sample")

    # ---- 1. coverage in the pre-training data
    log("\n" + "=" * 78)
    log("1. DRUG AND DISEASE CO-OCCUR IN THE PRE-TRAINING DATA")
    log("=" * 78)
    res["coverage"] = {}
    for thr in (1, 10, 100):
        rows = [{"src": f["src"], "rel": f["rel"], "named": int(f["cooc"] >= thr), "deg": f["deg"]}
                for f in F]
        ka = sum(r["named"] for r in rows if r["rel"] == "indication")
        na = sum(r["rel"] == "indication" for r in rows)
        kb = sum(r["named"] for r in rows if r["rel"] == "contraindication")
        nb = sum(r["rel"] == "contraindication" for r in rows)
        m = L.mh(L.tables_by_drug(rows, "indication", "contraindication"))
        by = defaultdict(list)
        for r in rows:
            if r["deg"] > 0:
                by[r["src"]].append(r)
        strata = [(np.array([[1.0 if r["rel"] == "indication" else 0.0, math.log(r["deg"])]
                             for r in rs]), np.array([r["named"] for r in rs]))
                  for rs in by.values() if len({r["rel"] for r in rs}) == 2]
        fit = L.clogit_fit(strata)
        adj = L.or_ci(fit["beta"][0], fit["se"][0]) if fit is not None else None
        res["coverage"][f"at_least_{thr}"] = {"ind_pct": 100 * ka / max(1, na),
                                              "contra_pct": 100 * kb / max(1, nb),
                                              "within_drug": m, "equal_edges": adj}
        log(f"  at least {thr:>3} co-occurrence(s): indication {100 * ka / max(1, na):5.1f}% "
            f"(n={na:,}), contraindication {100 * kb / max(1, nb):5.1f}% (n={nb:,})")
        log(f"      within-drug OR {L.fmt_or(m)}  p={L.fmt_p(m['p'])};  at equal edge counts "
            f"{L.fmt_or(adj) if adj else 'n/a'}")
    for rel in RELS:
        v = np.array([f["cooc"] for f in F if f["rel"] == rel])
        res["coverage"][f"median_{rel}"] = float(np.median(v)) if len(v) else None
        if len(v):
            log(f"  {rel:<17} co-occurrences: median {np.median(v):.0f}, "
                f"25th to 75th percentile {np.percentile(v, 25):.0f} to {np.percentile(v, 75):.0f}")

    # agreement with the prose measurement
    tiers = {(r["relation"], r["source"], r["target"]): int(r["tier_union"]) <= 2
             for r in L.read_csv("me_bal_union.csv", required=False) if r.get("tier_union", "") != ""}
    if tiers:
        res["vs_prose"] = {}
        log("\n  facts named in Wikipedia + PubMed, by co-occurrence in the pre-training data")
        for lab, sel in (("co-occur at least once", lambda f: f["cooc"] >= 1),
                         ("never co-occur", lambda f: f["cooc"] == 0)):
            ks = [tiers[k] for k, f in fact.items() if k in tiers and sel(f)]
            if ks:
                res["vs_prose"][lab] = {"n": len(ks), "named_pct": 100 * float(np.mean(ks))}
                log(f"      {lab:<24} n={len(ks):>5}  named in prose {100 * np.mean(ks):5.1f}%")

    # ---- outcomes of OLMo-2
    outcomes = {}
    for d in L.search_dirs():
        for p in sorted(glob.glob(os.path.join(d, "e5_probe_*.csv"))):
            tag = os.path.basename(p)[len("e5_probe_"):-4]
            for r in L.read_csv(p):
                if r["template"] == "null":
                    continue
                outcomes.setdefault(f"five-option probe, {r['template']} stems ({tag})", {})[
                    (r["relation"], r["source"], r["target"])] = int(r["correct"])
        for p in sorted(glob.glob(os.path.join(d, "abstain_OLMo*_clean.csv"))):
            tag = os.path.basename(p)[len("abstain_"):-len("_clean.csv")]
            name = f"harder questions, closed book ({tag})"
            if name in outcomes:
                continue
            for r in L.read_csv(p):
                if r["condition"] == "closed":
                    outcomes.setdefault(name, {})[(r["relation"], r["source"], r["target"])] = \
                        int(r["outcome"] == "correct")

    res["outcomes"] = {}
    fig_data = None
    for name, oc in outcomes.items():
        data = [dict(fact[k], y=v) for k, v in oc.items() if k in fact]
        if len(data) < 100:
            continue
        log("\n" + "=" * 78)
        log(f"2. ACCURACY BY CO-OCCURRENCE BAND: {name}")
        log("=" * 78)
        R = {"n": len(data), "bands": {}, "models": {}}
        log(f"  {'co-occurrences':<16}" + "".join(f"{rel:>30}" for rel in RELS))
        for bi, (_lo, _hi, lab) in enumerate(BANDS):
            cells = []
            R["bands"][lab] = {}
            for rel in RELS:
                ys = [d["y"] for d in data if d["rel"] == rel and band_of(d["cooc"]) == bi]
                w = L.wilson(sum(ys), len(ys)) if ys else (float("nan"),) * 3
                R["bands"][lab][rel] = {"n": len(ys), "pct": w}
                cells.append(f"{w[0]:5.1f}% [{w[1]:4.1f}, {w[2]:4.1f}] n={len(ys):<5}" if ys
                             else f"{'none':>30}")
            log(f"  {lab:<16}" + "".join(f"{c:>30}" for c in cells))
        for rel in RELS:
            ys = [d["y"] for d in data if d["rel"] == rel]
            R[f"acc_{rel}"] = 100 * float(np.mean(ys)) if ys else None
        log(f"  overall: indication {R['acc_indication']:.1f}%, contraindication "
            f"{R['acc_contraindication']:.1f}%")

        log("\n  3. logistic regression of a correct answer (SE clustered by drug)")
        y = np.array([d["y"] for d in data])
        ind = np.array([1.0 if d["rel"] == "indication" else 0.0 for d in data])
        lc = np.log1p(np.array([d["cooc"] for d in data], float))
        ld = np.log1p(np.array([d["n_drug"] for d in data], float))
        ls = np.log1p(np.array([d["n_dis"] for d in data], float))
        cl = [d["src"] for d in data]
        one = np.ones(len(data))
        specs = (("M0 relation", [one, ind], ["intercept", "indication"]),
                 ("M1 + log co-occurrence", [one, ind, lc], ["intercept", "indication", "log_cooc"]),
                 ("M2 + name frequencies", [one, ind, lc, ld, ls],
                  ["intercept", "indication", "log_cooc", "log_n_drug", "log_n_disease"]))
        b0 = None
        for mname, cols, names in specs:
            fit = L.logit_fit(np.column_stack(cols), y, cluster=cl)
            if fit is None:
                continue
            M = {n: {"beta": float(b), "se": float(s), "p": L.norm_p(b / s)}
                 for n, b, s in zip(names, fit["beta"], fit["se_robust"])}
            M["indication_or"] = L.or_ci(fit["beta"][1], fit["se_robust"][1])
            if b0 is None:
                b0 = fit["beta"][1]
            M["share_of_gap_accounted"] = float(1 - fit["beta"][1] / b0) if b0 else None
            R["models"][mname] = M
            extra = ""
            if "log_cooc" in M:
                extra = (f";  log co-occurrence {M['log_cooc']['beta']:+.3f} "
                         f"(p={L.fmt_p(M['log_cooc']['p'])})")
            log(f"    {mname:<24} indication OR {L.fmt_or(M['indication_or'])}  "
                f"p={L.fmt_p(M['indication_or']['p'])}{extra}")
            if mname != "M0 relation":
                log(f"    {'':<24} share of the relation gap (log odds) accounted for: "
                    f"{100 * M['share_of_gap_accounted']:.0f}%")
        res["outcomes"][name] = R
        if fig_data is None or "paper stems" in name:
            fig_data = (name, R)

    L.write_json(os.path.join(out, "e5_pretraining.json"), res)
    plt = L.style()
    fig = e5_fig(plt, F, fig_data)
    L.save(fig, "e5_pretraining")
    plt.close(fig)
    log(f"\nwrote {os.path.relpath(out, L.ROOT)}/e5_pretraining.json, figures/e5_pretraining")
    log.close()
    return res


def e5_fig(plt, F, fig_data):
    n_ax = 2 if fig_data else 1
    fig, axes = plt.subplots(1, n_ax, figsize=(7.2 if n_ax == 2 else 3.5, 2.6), squeeze=False)
    ax = axes[0][0]
    x = np.arange(len(BANDS))
    for j, rel in enumerate(RELS):
        v = [f["cooc"] for f in F if f["rel"] == rel]
        sh = [100 * sum(band_of(c) == i for c in v) / max(1, len(v)) for i in range(len(BANDS))]
        ax.bar(x + (j - 0.5) * 0.38, sh, 0.36, color=L.REL_COLOR[rel],
               hatch="///" if rel == "contraindication" else None, edgecolor="white", linewidth=0,
               label=rel.capitalize())
    ax.set_xticks(x)
    ax.set_xticklabels([b[2] for b in BANDS])
    ax.set_xlabel("Co-occurrences of drug and disease\nin OLMo-2 pre-training data")
    ax.set_ylabel("Facts (%)")
    ax.set_title("Exposure in pre-training data")
    ax.yaxis.grid(True, color="#DDDDDD", lw=0.6)
    ax.set_axisbelow(True)
    ax.legend(loc="upper right", handlelength=1.2)
    if fig_data:
        name, R = fig_data
        bx = axes[0][1]
        for rel, mk in (("indication", "o"), ("contraindication", "D")):
            xs, ys, los, his = [], [], [], []
            for i, (_a, _b, lab) in enumerate(BANDS):
                c = R["bands"][lab][rel]
                if c["n"] >= 15:
                    xs.append(i)
                    ys.append(c["pct"][0])
                    los.append(c["pct"][0] - c["pct"][1])
                    his.append(c["pct"][2] - c["pct"][0])
            bx.errorbar(np.array(xs) + (-0.06 if rel == "indication" else 0.06), ys, yerr=[los, his],
                        fmt="-", marker=mk, color=L.REL_COLOR[rel], ms=4.5, lw=1.4, capsize=2,
                        mec="white", mew=0.5, label=rel.capitalize())
        bx.set_xticks(x)
        bx.set_xticklabels([b[2] for b in BANDS])
        bx.set_xlabel("Co-occurrences of drug and disease\nin OLMo-2 pre-training data")
        bx.set_ylabel("OLMo-2 accuracy, closed book (%)")
        bx.set_title("Accuracy by exposure")
        bx.yaxis.grid(True, color="#DDDDDD", lw=0.6)
        bx.set_axisbelow(True)
        bx.margins(x=0.08)
        bx.legend(loc="upper left", handlelength=1.6)
        fig.subplots_adjust(wspace=0.32)
    return fig


if __name__ == "__main__":
    main()
