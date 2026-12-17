#!/usr/bin/env python3
"""E4. Formal contraindications vs. warnings. (Reviewer 3, point 3; Reviewer 1)

PrimeKG's contraindication edges come from DrugCentral. In text, most of them
are stated as warnings or precautions, not as formal "must not be used"
statements. This script puts every claim of the paper under two definitions:

  formal     the naming sentence says the drug must not be used (judge: contra)
  any limit  formal, or the sentence warns of harm or asks for caution
             (judge: contra or warn). This is the paper's "limits".

and reports, per corpus (Wikipedia, PubMed, whole FDA label):
  A. what the naming sentences of contraindication facts say, by the model
     judge on every named fact and by the four annotators on the audit sample
  B. coverage and the within-drug odds ratio of indications against
     contraindications under each definition, raw and at equal edge counts
  C. the label's own Contraindications section against the whole label

Reads relcheck_judged.csv (bash relcheck.sh submit + report), the audit sheets
and me_label_own.csv / me_label_any.csv.

    python3 camera_ready/e4_strict_broad.py

Writes results/camera_ready/e4_strict_broad.{txt,json}, e4_definitions.csv and
figures/e4_strict_broad.
"""
import math
import os
import sys
from collections import Counter, defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cr_lib as L  # noqa: E402

CORPORA = (("wikipedia", "Wikipedia"), ("pubmed", "PubMed abstracts"),
           ("label", "FDA label, whole"))
AUDIT_CODES = {"t": "treat", "c": "contra", "w": "warn", "m": "none", "n": "none"}
DEFS = (("named", "named (paper's measure)"),
        ("any_limit", "any limit: formal or warning"),
        ("formal", "formal contraindication only"),
        ("warning", "warning or precaution only"))


def supported(r, how):
    if not int(r["named"]):
        return False
    if how == "named":
        return True
    j = r.get("judge", "")
    if r["relation"] == "indication":
        return j == "treat"
    return {"any_limit": j in ("contra", "warn"), "formal": j == "contra",
            "warning": j == "warn"}[how]


def majority(votes):
    c = Counter(v for v in votes if v).most_common()
    if not c or (len(c) > 1 and c[0][1] == c[1][1]):
        return None
    return c[0][0]


def main():
    out = L.out_dir()
    log = L.Tee(os.path.join(out, "e4_strict_broad.txt"))
    rows = L.read_csv("relcheck_judged.csv", required=False)
    log("E4. FORMAL CONTRAINDICATIONS VS. WARNINGS")
    if not rows:
        log("E4 skipped: relcheck_judged.csv not found (run: bash relcheck.sh submit, "
            "then bash relcheck.sh report)")
        return None
    deg = L.degrees(["pkg_ind_d2d.csv", "pkg_con_d2dis.csv"])
    res = {"composition_judge": {}, "composition_audit": {}, "definitions": {}, "label_sections": {}}

    # ---- A. what the naming sentences say
    log("\n" + "=" * 78)
    log("A. WHAT THE SENTENCE THAT NAMES A CONTRAINDICATION FACT SAYS")
    log("=" * 78)
    log("  model judge, every named contraindication fact (% [95% Wilson CI])")
    log(f"  {'corpus':<20}{'n':>5}  {'must not use':>22} {'warning/caution':>22} "
        f"{'treats':>8} {'no link':>8}")
    for ck, cname in CORPORA:
        nm = [r for r in rows if r["corpus"] == ck and r["relation"] == "contraindication"
              and int(r["named"]) and r.get("judge")]
        if not nm:
            continue
        n = len(nm)
        c = Counter(r["judge"] for r in nm)
        comp = {k: {"k": c[k], "pct": L.wilson(c[k], n)} for k in ("contra", "warn", "treat", "none")}
        comp["n"] = n
        res["composition_judge"][ck] = comp
        f = lambda k: f"{comp[k]['pct'][0]:5.1f} [{comp[k]['pct'][1]:4.1f}, {comp[k]['pct'][2]:4.1f}]"  # noqa: E731
        log(f"  {cname:<20}{n:>5}  {f('contra'):>22} {f('warn'):>22} "
            f"{comp['treat']['pct'][0]:>7.1f}% {comp['none']['pct'][0]:>7.1f}%")

    sheet = L.read_csv("audit_sheet_merged.csv", required=False)
    key = {r["item"]: r for r in L.read_csv("audit_key.csv", required=False)}
    if sheet and key:
        cols = [c for c in sheet[0] if c.endswith("_label") and c != "your_label"] or ["your_label"]
        log(f"\n  {len(cols)} annotators, majority label, audit sample of named sentences")
        log(f"  {'relation':<18}{'corpus':<12}{'n':>4}  {'must not use':>13} {'warning':>9} "
            f"{'treats':>8} {'no link':>8}")
        for rel in ("contraindication", "indication"):
            for ck in ("wikipedia", "label", "pubmed"):
                g = []
                for r in sheet:
                    k = key.get(r["item"])
                    if not k or k["relation"] != rel or k["corpus"] != ck:
                        continue
                    m = majority([AUDIT_CODES.get((r.get(c) or "").strip().lower()[:1])
                                  for c in cols])
                    if m:
                        g.append(m)
                if not g:
                    continue
                n = len(g)
                comp = {k: {"k": g.count(k), "pct": L.wilson(g.count(k), n)}
                        for k in ("contra", "warn", "treat", "none")}
                comp["n"] = n
                res["composition_audit"][f"{rel}|{ck}"] = comp
                log(f"  {rel:<18}{ck:<12}{n:>4}  {comp['contra']['pct'][0]:>12.1f}% "
                    f"{comp['warn']['pct'][0]:>8.1f}% {comp['treat']['pct'][0]:>7.1f}% "
                    f"{comp['none']['pct'][0]:>7.1f}%")

    # ---- B. coverage and odds ratios under each definition
    log("\n" + "=" * 78)
    log("B. COVERAGE AND WITHIN-DRUG ODDS RATIO UNDER EACH DEFINITION")
    log("=" * 78)
    log("  An indication counts when the judge reads 'treats'. OR is indication /")
    log("  contraindication within drug (Mantel-Haenszel, RBG 95% CI); 'equal edges' is")
    log("  the conditional-logit OR at equal edge counts (see E1).")
    table = []
    for ck, cname in CORPORA:
        rs = [r for r in rows if r["corpus"] == ck]
        if not rs:
            continue
        res["definitions"][ck] = {}
        log(f"\n  {cname}  (facts: {sum(r['relation'] == 'indication' for r in rs):,} indication, "
            f"{sum(r['relation'] == 'contraindication' for r in rs):,} contraindication)")
        log(f"  {'definition':<32}{'ind %':>7}{'contra %':>10}   {'OR [95% CI]':<22}"
            f"{'p':<10} equal edges OR [95% CI]")
        for how, hname in DEFS:
            data = [{"src": r["drug"], "rel": r["relation"], "named": int(supported(r, how)),
                     "deg": deg.get((r["drug"], r["relation"]), 0)} for r in rs]
            ka = sum(d["named"] for d in data if d["rel"] == "indication")
            na = sum(d["rel"] == "indication" for d in data)
            kb = sum(d["named"] for d in data if d["rel"] == "contraindication")
            nb = sum(d["rel"] == "contraindication" for d in data)
            m = L.mh(L.tables_by_drug(data, "indication", "contraindication"))
            by = defaultdict(list)
            for d in data:
                if d["deg"] > 0:
                    by[d["src"]].append(d)
            strata = [(np.array([[1.0 if d["rel"] == "indication" else 0.0, math.log(d["deg"])]
                                 for d in ds]), np.array([d["named"] for d in ds]))
                      for ds in by.values() if len({d["rel"] for d in ds}) == 2]
            fit = L.clogit_fit(strata) if kb >= 10 else None
            adj = L.or_ci(fit["beta"][0], fit["se"][0]) if fit is not None else None
            res["definitions"][ck][how] = {"ind_pct": 100 * ka / na, "contra_pct": 100 * kb / nb,
                                           "ind_k": ka, "contra_k": kb, "within_drug": m,
                                           "equal_edges": adj}
            log(f"  {hname:<32}{100 * ka / na:>7.2f}{100 * kb / nb:>10.2f}   {L.fmt_or(m):<22}"
                f"{L.fmt_p(m['p']):<10} {L.fmt_or(adj) if adj else 'too few named facts'}")
            table.append({"corpus": cname, "definition": how, "indication_pct": round(100 * ka / na, 2),
                          "contraindication_pct": round(100 * kb / nb, 2),
                          "or": round(m["or"], 2) if m["or"] == m["or"] else "",
                          "lo": round(m["lo"], 2) if m["lo"] == m["lo"] else "",
                          "hi": round(m["hi"], 2) if m["hi"] == m["hi"] else "", "p": m["p"],
                          "or_equal_edges": round(adj["or"], 2) if adj else "",
                          "lo_equal_edges": round(adj["lo"], 2) if adj else "",
                          "hi_equal_edges": round(adj["hi"], 2) if adj else ""})
    L.write_csv(os.path.join(out, "e4_definitions.csv"), table)

    # ---- C. label sections
    own = {r["id"]: r for r in L.read_csv("me_label_own.csv", required=False)}
    anyl = {r["id"]: r for r in L.read_csv("me_label_any.csv", required=False)}
    if own and anyl:
        log("\n" + "=" * 78)
        log("C. WHERE IN THE FDA LABEL (name match, tiers 0 to 2)")
        log("=" * 78)
        for rel, sec in (("contraindication", "Contraindications"),
                         ("indication", "Indications and Usage")):
            ids = [i for i, r in anyl.items() if r["relation"] == rel and i in own]
            n = len(ids)
            k_any = sum(int(anyl[i]["tier"]) <= 2 for i in ids)
            k_own = sum(int(own[i]["tier"]) <= 2 for i in ids)
            k_both = sum(int(anyl[i]["tier"]) <= 2 and int(own[i]["tier"]) <= 2 for i in ids)
            res["label_sections"][rel] = {"n": n, "whole_label": L.wilson(k_any, n),
                                          "own_section": L.wilson(k_own, n),
                                          "named_anywhere": k_any, "of_those_in_own_section": k_both,
                                          "share_in_own_section": 100 * k_both / max(1, k_any)}
            log(f"  {rel:<17} n={n:,}: whole label {100 * k_any / n:5.2f}%, {sec} section "
                f"{100 * k_own / n:5.2f}%")
            log(f"  {'':<17} of the {k_any} facts the label names, {k_both} "
                f"({100 * k_both / max(1, k_any):.1f}%) are named in the {sec} section")

    L.write_json(os.path.join(out, "e4_strict_broad.json"), res)
    plt = L.style()
    fig = e4_fig(plt, res)
    L.save(fig, "e4_strict_broad")
    plt.close(fig)
    log(f"\nwrote {os.path.relpath(out, L.ROOT)}/e4_strict_broad.json, e4_definitions.csv, "
        f"figures/e4_strict_broad")
    log.close()
    return res


def e4_fig(plt, res):
    c_formal, c_warn = "#B8431B", "#F2A27E"
    fig, (ax, bx) = plt.subplots(1, 2, figsize=(7.2, 2.7), gridspec_kw={"width_ratios": [1.15, 1]})
    cs = [(k, n) for k, n in CORPORA if k in res["definitions"]]
    x = np.arange(len(cs))
    for i, (ck, _n) in enumerate(cs):
        D = res["definitions"][ck]
        ind = D["any_limit"]["ind_pct"]
        fo, wa = D["formal"]["contra_pct"], D["warning"]["contra_pct"]
        ax.bar(i - 0.2, ind, 0.38, color=L.C_IND, label="Indication, stated as treatment" if i == 0 else None)
        ax.bar(i + 0.2, wa, 0.38, color=c_warn, hatch="///", edgecolor="white", linewidth=0,
               label="Contraindication, stated as warning" if i == 0 else None)
        ax.bar(i + 0.2, fo, 0.38, bottom=wa, color=c_formal,
               label="Contraindication, stated as must not use" if i == 0 else None)
        ax.text(i - 0.2, ind + 0.5, f"{ind:.1f}", ha="center", va="bottom", fontsize=7.5)
        ax.text(i + 0.2, wa + fo + 0.5, f"{wa + fo:.1f}", ha="center", va="bottom", fontsize=7.5)
    ax.set_xticks(x)
    ax.set_xticklabels([n.replace(" abstracts", "\nabstracts").replace(", whole", "\n(whole)")
                        for _k, n in cs])
    ax.set_ylabel("Facts stated in text (%)")
    ymax = max(max(res["definitions"][k]["any_limit"]["ind_pct"],
                   res["definitions"][k]["any_limit"]["contra_pct"]) for k, _ in cs)
    ax.set_ylim(0, ymax * 1.7)
    ax.yaxis.grid(True, color="#DDDDDD", lw=0.6)
    ax.set_axisbelow(True)
    ax.legend(loc="upper left", handlelength=1.2, borderaxespad=0.2)
    ax.set_title("Coverage by how the fact is stated")

    bars = []
    for ck, cname in CORPORA:
        if ck in res["composition_judge"]:
            bars.append((f"{cname.replace(', whole', '')}, judge", res["composition_judge"][ck]))
    for ck, cname in (("wikipedia", "Wikipedia"), ("label", "FDA label")):
        k = f"contraindication|{ck}"
        if k in res["composition_audit"]:
            bars.append((f"{cname}, annotators", res["composition_audit"][k]))
    ys = np.arange(len(bars))[::-1]
    for y, (name, comp) in zip(ys, bars):
        left = 0.0
        for k, col, lab in (("contra", c_formal, "Must not use"), ("warn", c_warn, "Warning"),
                            ("other", "#C9C9C9", "Other")):
            v = comp[k]["pct"][0] if k != "other" else comp["treat"]["pct"][0] + comp["none"]["pct"][0]
            bx.barh(y, v, left=left, color=col, height=0.66, edgecolor="white", linewidth=0.6,
                    label=lab if y == ys[0] else None)
            if v >= 8:
                bx.text(left + v / 2, y, f"{v:.0f}", ha="center", va="center", fontsize=7.5,
                        color="white" if k == "contra" else "#222222")
            left += v
    bx.set_yticks(ys)
    bx.set_yticklabels([f"{n} (n={c['n']})" for n, c in bars])
    bx.tick_params(axis="y", length=0)
    bx.set_xlim(0, 100)
    bx.set_xlabel("Named contraindication facts (%)")
    bx.set_title("What the naming sentence says")
    bx.legend(loc="upper center", bbox_to_anchor=(0.3, -0.26), ncol=3, handlelength=1.2,
              columnspacing=1.2)
    fig.subplots_adjust(wspace=0.75)
    return fig


if __name__ == "__main__":
    main()
