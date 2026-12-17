#!/usr/bin/env python3
"""E3 report. Closed-book accuracy per relation under every prompt template.

Reads e3_probe_<model>.csv (from e3_probe_templates.py) for every model found,
and the paper's own probe outputs p1_edges_d2_<model>.csv as the "paper"
template. Reports, per model and template:
  accuracy per relation with a Wilson interval (chance is 20%)
  indication minus contraindication, bootstrap over drugs
  the same after subtracting each option's score under the "null" stem
  (calibrated; removes any advantage an option has as a likely disease name)
and, across model sizes, the gain from the smallest to the largest model.

Also reports E3b when its outputs exist: the harder questions (sibling options
plus "Not enough information") asked closed book with one parallel wording for
both relations, against the paper's wording, on the same questions.

    python3 camera_ready/e3_report.py

Writes results/camera_ready/e3_templates.{txt,json,csv} and figures/e3_templates.
"""
import glob
import json
import os
import re
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cr_lib as L  # noqa: E402
import e3_templates as T  # noqa: E402

RELS = ("indication", "contraindication")


def size_of(tag):
    m = re.search(r"(\d+(?:\.\d+)?)\s*[bB](?![a-zA-Z])", tag)
    return float(m.group(1)) if m else float("nan")


def discover():
    tags = {}
    for d in L.search_dirs() + [os.path.join(L.out_dir(), "csv")]:
        for p in sorted(glob.glob(os.path.join(d, "e3_probe_*.csv"))):
            t = os.path.basename(p)[len("e3_probe_"):-4]
            tags.setdefault(t, p)
    return tags


def gap_ci(rows_a, rows_b, B=5000, seed=0):
    """indication minus contraindication accuracy, bootstrap over drugs."""
    drugs = list(dict.fromkeys([r[0] for r in rows_a] + [r[0] for r in rows_b]))
    ix = {d: i for i, d in enumerate(drugs)}
    S = np.zeros((len(drugs), 4))
    for d, c in rows_a:
        S[ix[d], 0] += c
        S[ix[d], 1] += 1
    for d, c in rows_b:
        S[ix[d], 2] += c
        S[ix[d], 3] += 1
    tot = S.sum(axis=0)
    est = 100 * (tot[0] / tot[1] - tot[2] / tot[3])
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(drugs), (B, len(drugs)))
    bs = S[pick].sum(axis=1)
    v = 100 * (bs[:, 0] / np.maximum(bs[:, 1], 1) - bs[:, 2] / np.maximum(bs[:, 3], 1))
    return float(est), float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))


def main():
    out = L.out_dir()
    log = L.Tee(os.path.join(out, "e3_templates.txt"))
    log("E3. CLOSED-BOOK PROBE UNDER SEVERAL PROMPT TEMPLATES")
    files = discover()
    if not files:
        log("E3 has no outputs yet (e3_probe_<model>.csv). Run: bash camera_ready/run.sh e3")
        log.close()
        return None
    log("stems (drug shown as X):")
    for t in ("paper",) + T.NEW_TEMPLATES + ("null",):
        for rel in RELS:
            log(f"  {t:<14} {rel:<17} " + T.stem(t, rel, "X").replace("\n", " / "))
            if t == "null":
                break

    res, table = {}, []
    for tag in sorted(files, key=size_of):
        rows = L.read_csv(files[tag])
        by = defaultdict(dict)                     # template -> id -> row
        for r in rows:
            by[r["template"]][r["id"]] = r
        # the paper's own run as the "paper" template
        shipped = {r["id"]: r for r in L.read_csv(f"p1_edges_d2_{tag}.csv", required=False)
                   if r.get("mc_correct", "") != ""}
        check = None
        if "paper" in by and shipped:
            common = [i for i in by["paper"] if i in shipped]
            if common:
                check = 100 * np.mean([int(by["paper"][i]["correct"]) == int(shipped[i]["mc_correct"])
                                       for i in common])
        if "paper" not in by and shipped:
            for i, r in shipped.items():
                if r["relation"] in RELS:
                    by["paper"][i] = {"id": i, "relation": r["relation"], "source": r["source"],
                                      "correct": r["mc_correct"]}
        null = by.get("null", {})
        res[tag] = {"size_b": size_of(tag), "templates": {}, "paper_rerun_agreement": check}
        log("\n" + "=" * 78)
        log(f"{tag}")
        log("=" * 78)
        if check is not None:
            log(f"  rerun of the paper stems agrees with the shipped probe on {check:.1f}% of questions")
        log(f"  {'template':<14}{'indication':>22}{'contraindication':>24}   "
            f"{'gap [95% CI]':<22}{'calibrated: ind':>16}{'contra':>8}")
        for t in ("paper",) + T.NEW_TEMPLATES:
            if t not in by:
                continue
            acc, pairs, cal = {}, {}, {}
            for rel in RELS:
                rs = [r for r in by[t].values() if r["relation"] == rel]
                if not rs:
                    continue
                k = sum(int(r["correct"]) for r in rs)
                acc[rel] = (k, len(rs)) + L.wilson(k, len(rs))
                pairs[rel] = [(r["source"], int(r["correct"])) for r in rs]
                if null and "sum_lp" in rs[0]:
                    c = n = 0
                    for r in rs:
                        nl = null.get(r["id"])
                        if nl is None:
                            continue
                        s = np.array(json.loads(r["sum_lp"])) - np.array(json.loads(nl["sum_lp"]))
                        c += int(int(np.argmax(s)) == int(r["gold"]))
                        n += 1
                    if n:
                        cal[rel] = 100 * c / n
            if len(acc) < 2:
                continue
            g = gap_ci(pairs["indication"], pairs["contraindication"])
            res[tag]["templates"][t] = {
                "indication": {"k": acc["indication"][0], "n": acc["indication"][1],
                               "pct": acc["indication"][2:]},
                "contraindication": {"k": acc["contraindication"][0], "n": acc["contraindication"][1],
                                     "pct": acc["contraindication"][2:]},
                "gap": g, "calibrated": cal}
            f = lambda rel: (f"{acc[rel][2]:5.1f} [{acc[rel][3]:4.1f}, {acc[rel][4]:4.1f}]")  # noqa: E731
            log(f"  {t:<14}{f('indication'):>22}{f('contraindication'):>24}   "
                f"{g[0]:+5.1f} [{g[1]:+.1f}, {g[2]:+.1f}]     "
                f"{cal.get('indication', float('nan')):>12.1f}{cal.get('contraindication', float('nan')):>8.1f}")
            table.append({"model": tag, "size_b": size_of(tag), "template": t,
                          "n_per_relation": acc["indication"][1],
                          "indication": round(acc["indication"][2], 2),
                          "contraindication": round(acc["contraindication"][2], 2),
                          "gap": round(g[0], 2), "gap_lo": round(g[1], 2), "gap_hi": round(g[2], 2),
                          "indication_calibrated": round(cal["indication"], 2) if "indication" in cal else "",
                          "contraindication_calibrated": round(cal["contraindication"], 2)
                          if "contraindication" in cal else ""})
        new = [res[tag]["templates"][t] for t in T.NEW_TEMPLATES if t in res[tag]["templates"]]
        if new:
            for rel in RELS:
                v = [x[rel]["pct"][0] for x in new]
                res[tag].setdefault("new_templates", {})[rel] = {
                    "mean": float(np.mean(v)), "min": float(min(v)), "max": float(max(v))}
            m = res[tag]["new_templates"]
            log(f"  new templates:  indication mean {m['indication']['mean']:.1f} "
                f"(range {m['indication']['min']:.1f} to {m['indication']['max']:.1f}); "
                f"contraindication mean {m['contraindication']['mean']:.1f} "
                f"(range {m['contraindication']['min']:.1f} to {m['contraindication']['max']:.1f})")

    # scale gain per template
    tags = sorted(res, key=lambda t: res[t]["size_b"])
    if len(tags) >= 2:
        lo, hi = tags[0], tags[-1]
        log("\n" + "=" * 78)
        log(f"GAIN FROM SCALE ({lo} to {hi}), points")
        log("=" * 78)
        res["_scale_gain"] = {}
        for t in ("paper",) + T.NEW_TEMPLATES:
            if t in res[lo]["templates"] and t in res[hi]["templates"]:
                g = {rel: res[hi]["templates"][t][rel]["pct"][0] - res[lo]["templates"][t][rel]["pct"][0]
                     for rel in RELS}
                res["_scale_gain"][t] = g
                log(f"  {t:<14} indication {g['indication']:+5.1f}   contraindication "
                    f"{g['contraindication']:+5.1f}")
        worst = max((res[m]["templates"][t]["contraindication"]["pct"][0], m, t)
                    for m in tags for t in res[m]["templates"])
        log(f"\n  highest contraindication accuracy over all models and templates: "
            f"{worst[0]:.1f}% ({worst[1]}, {worst[2]}); chance is 20%")

    # ---- E3b: parallel wording on the harder questions, closed book
    e3b = {}
    for d in L.search_dirs():
        for p in sorted(glob.glob(os.path.join(d, "abstain_*_parallel.csv"))):
            tag = os.path.basename(p)[len("abstain_"):-len("_parallel.csv")]
            base = L.find(f"abstain_{tag}_clean.csv", required=False)
            if tag in e3b or base is None:
                continue
            new = {r["id"]: r for r in L.read_csv(p) if r["condition"] == "closed"}
            old = {r["id"]: r for r in L.read_csv(base) if r["condition"] == "closed"}
            common = sorted(set(new) & set(old))
            if not common:
                continue
            e3b[tag] = {"n_common": len(common)}
            for rel in RELS:
                ids = [i for i in common if new[i]["relation"] == rel]
                a_old = [old[i]["outcome"] == "correct" for i in ids]
                a_new = [new[i]["outcome"] == "correct" for i in ids]
                b = sum(n and not o for n, o in zip(a_new, a_old))
                c = sum(o and not n for n, o in zip(a_new, a_old))
                e3b[tag][rel] = {"n": len(ids), "paper_wording": 100 * np.mean(a_old),
                                 "parallel_wording": 100 * np.mean(a_new),
                                 "decline_paper": 100 * np.mean([old[i]["outcome"] == "abstain" for i in ids]),
                                 "decline_parallel": 100 * np.mean([new[i]["outcome"] == "abstain" for i in ids]),
                                 "p_mcnemar": L.mcnemar_exact(b, c)}
    if e3b:
        log("\n" + "=" * 78)
        log("E3b. HARDER QUESTIONS, CLOSED BOOK, PAPER WORDING VS. ONE PARALLEL WORDING")
        log("=" * 78)
        log('  paper:    "Which disease is X used to treat?" / "In patients with which disease must X not be given?"')
        log('  parallel: "Which disease is an indication of X?" / "Which disease is a contraindication of X?"')
        log(f"  {'model':<28}{'relation':<18}{'n':>4} {'paper':>7} {'parallel':>9} "
            f"{'declines':>9} {'declines':>9}  p")
        log(f"  {'':<28}{'':<18}{'':>4} {'':>7} {'':>9} {'paper':>9} {'parallel':>9}")
        for tag, d in e3b.items():
            for rel in RELS:
                x = d[rel]
                log(f"  {tag:<28}{rel:<18}{x['n']:>4} {x['paper_wording']:>6.1f}% "
                    f"{x['parallel_wording']:>8.1f}% {x['decline_paper']:>8.1f}% "
                    f"{x['decline_parallel']:>8.1f}%  {L.fmt_p(x['p_mcnemar'])}")
        res["_e3b"] = e3b

    L.write_csv(os.path.join(out, "e3_templates.csv"), table)
    L.write_json(os.path.join(out, "e3_templates.json"), res)
    plt = L.style()
    fig = e3_fig(plt, res)
    if fig is not None:
        L.save(fig, "e3_templates")
        plt.close(fig)
    log(f"\nwrote {os.path.relpath(out, L.ROOT)}/e3_templates.json, e3_templates.csv, "
        f"figures/e3_templates")
    log.close()
    return res


def e3_fig(plt, res):
    tags = sorted([t for t in res if not t.startswith("_")], key=lambda t: res[t]["size_b"])
    temps = [t for t in ("paper",) + T.NEW_TEMPLATES if any(t in res[m]["templates"] for m in tags)]
    if not temps or not tags:
        return None
    fig, axes = plt.subplots(1, len(temps), figsize=(7.2, 2.3), sharey=True, squeeze=False)
    axes = axes[0]
    top = 0
    for ax, t in zip(axes, temps):
        ms = [m for m in tags if t in res[m]["templates"]]
        x = np.arange(len(ms))
        for rel, mk in (("indication", "o"), ("contraindication", "D")):
            y = np.array([res[m]["templates"][t][rel]["pct"][0] for m in ms])
            lo = np.array([res[m]["templates"][t][rel]["pct"][1] for m in ms])
            hi = np.array([res[m]["templates"][t][rel]["pct"][2] for m in ms])
            ax.fill_between(x, lo, hi, color=L.REL_COLOR[rel], alpha=0.14, lw=0)
            ax.plot(x, y, "-", marker=mk, color=L.REL_COLOR[rel], ms=4, lw=1.5, mec="white",
                    mew=0.5, label=rel.capitalize())
            top = max(top, hi.max())
        ax.axhline(20, color="#444444", lw=0.8, ls=(0, (4, 3)))
        ax.set_xticks(x)
        ax.set_xticklabels([f"{res[m]['size_b']:g}B" if res[m]["size_b"] == res[m]["size_b"]
                            else m[:6] for m in ms], rotation=0)
        ax.set_title(T.PRETTY.get(t, t))
        ax.yaxis.grid(True, color="#DDDDDD", lw=0.6)
        ax.set_axisbelow(True)
        ax.margins(x=0.12)
    axes[0].set_ylabel("Accuracy, closed book (%)")
    axes[0].set_ylim(10, max(60, top + 4))
    axes[0].text(0.02, 20.8, "chance", transform=axes[0].get_yaxis_transform(), fontsize=7.5,
                 color="#444444", va="bottom")
    axes[len(temps) // 2].set_xlabel("Qwen2.5-Instruct parameters")
    axes[0].legend(loc="lower left", bbox_to_anchor=(0.0, 1.14), ncol=2, handlelength=1.6,
                   borderaxespad=0)
    fig.subplots_adjust(wspace=0.08)
    return fig


if __name__ == "__main__":
    main()
