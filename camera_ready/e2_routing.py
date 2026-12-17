#!/usr/bin/env python3
"""E2. Routing safety questions to the FDA label, over ALL routed questions.
(Reviewer 3, point 2)

The paper reports the gain from the label on the questions whose label names
the answer. This script reports the unconditional result next to it, and a
routing policy that needs no knowledge of the answer.

Reads the per-question outcomes already produced by the pipeline:
  abstain_<model>_clean.csv   closed book and the prose passage
  abstain_<model>_label.csv   the same questions with the FDA label passage
  me_label_any.csv            whether the whole label names the answer

Conditions compared on the same questions (drugs with a label):
  closed            no passage
  prose             Wikipedia + PubMed passage for every question
  label             FDA label passage for every question
  routed            indications read prose, contraindications read the label
  routed+fallback   as routed; when the model declines on the label passage,
                    its answer from the prose passage is used instead.
                    Uses only the model's own decline, so it is deployable.
  prose+fallback    the reverse order for contraindications: prose first, the
                    label passage when the model declines. Same two passages,
                    so it separates the effect of routing order from the
                    effect of a second passage.
  oracle            contraindications read the label only when the label
                    names the answer, otherwise prose. Needs the answer, so
                    it is an upper bound for routing, not a system.

Statistics: differences are in percentage points, averaged over models per
question; 95% intervals by bootstrap over drugs (questions about the same
drug are resampled together) and a sign-flip permutation p-value over drugs.
Per model, the label vs. prose comparison is an exact McNemar test.

    python3 camera_ready/e2_routing.py

Writes results/camera_ready/e2_routing.{txt,json}, e2_policies.csv and
figures/e2_routing.
"""
import glob
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cr_lib as L  # noqa: E402

RELS = ("indication", "contraindication")
OUTS = ("correct", "wrong", "abstain")
POLICIES = ("closed", "prose", "label", "routed", "routed+fallback", "prose+fallback", "oracle")


def discover_models():
    tags = []
    for d in L.search_dirs():
        for p in sorted(glob.glob(os.path.join(d, "abstain_*_label.csv"))):
            t = os.path.basename(p)[len("abstain_"):-len("_label.csv")]
            if t not in tags and L.find(f"abstain_{t}_clean.csv", required=False):
                tags.append(t)
    return tags


def load_model(tag):
    d = {}
    for r in L.read_csv(f"abstain_{tag}_clean.csv"):
        c = {"closed": "closed", "passage": "prose"}.get(r["condition"])
        if c:
            d[(r["id"], c)] = r["outcome"]
    for r in L.read_csv(f"abstain_{tag}_label.csv"):
        if r["condition"] == "passage":
            d[(r["id"], "label")] = r["outcome"]
    return d


def policy_outcome(pol, rel, o, label_names):
    """o: dict closed/prose/label -> outcome for one model and question."""
    if pol in ("closed", "prose", "label"):
        return o[pol]
    if rel == "indication":
        return o["prose"]
    if pol == "routed":
        return o["label"]
    if pol == "routed+fallback":
        return o["prose"] if o["label"] == "abstain" else o["label"]
    if pol == "prose+fallback":
        return o["label"] if o["prose"] == "abstain" else o["prose"]
    if pol == "oracle":
        return o["label"] if label_names else o["prose"]
    raise ValueError(pol)


def main():
    out = L.out_dir()
    log = L.Tee(os.path.join(out, "e2_routing.txt"))
    env = os.environ.get("E2_MODELS", "").split()
    tags = env or discover_models()
    if not tags:
        log("E2 skipped: no abstain_<model>_label.csv found (run: bash relcheck.sh submit)")
        return None
    per = {t: load_model(t) for t in tags}

    meta = {}
    for t in tags:
        for r in L.read_csv(f"abstain_{t}_label.csv"):
            meta[r["id"]] = (r["relation"], r["source"], r["target"], r["group"])
    qs = sorted(q for q in meta if all(all((q, c) in per[t] for c in ("closed", "prose", "label"))
                                       for t in tags))
    named = {}
    for r in L.read_csv("me_label_any.csv", required=False):
        named[(r["relation"], r["source"], r["target"])] = int(r["tier"]) <= 2
    lab_named = {q: named.get(meta[q][:3]) for q in qs}

    log("E2. ROUTING OVER ALL ROUTED QUESTIONS")
    log(f"{len(qs):,} questions whose drug has an FDA label, answered in all three "
        f"conditions by: {', '.join(tags)}")
    n_drugs = len({meta[q][1] for q in qs})
    log(f"{n_drugs} drugs; contraindication questions "
        f"{sum(meta[q][0] == 'contraindication' for q in qs)}, indication questions "
        f"{sum(meta[q][0] == 'indication' for q in qs)}")

    def outc(t, q, pol):
        o = {c: per[t][(q, c)] for c in ("closed", "prose", "label")}
        return policy_outcome(pol, meta[q][0], o, bool(lab_named[q]))

    def share(qset, pol, models, what):
        if not qset:
            return float("nan")
        return 100 * float(np.mean([[outc(t, q, pol) == what for t in models] for q in qset]))

    def diff(qset, pol_a, pol_b, models, what="correct"):
        d = [100 * np.mean([(outc(t, q, pol_a) == what) - (outc(t, q, pol_b) == what)
                            for t in models]) for q in qset]
        return L.mean_diff_cluster(d, [meta[q][1] for q in qset])

    res = {"models": tags, "n_questions": len(qs), "n_drugs": n_drugs, "policies": {},
           "label_minus_prose": {}, "by_label_names": {}, "per_model": {}}
    sets = {"contraindication": [q for q in qs if meta[q][0] == "contraindication"],
            "indication": [q for q in qs if meta[q][0] == "indication"], "all": qs}

    # ---- 1. unconditional: label minus prose, per relation
    log("\n" + "=" * 78)
    log("1. LABEL PASSAGE MINUS PROSE PASSAGE, ALL QUESTIONS OF THE RELATION (pooled models)")
    log("=" * 78)
    log(f"  {'relation':<18}{'n':>5}  {'outcome':<8} {'prose':>7} {'label':>7}  "
        f"{'difference [95% CI]':<26} p")
    for rel in RELS:
        qset = sets[rel]
        res["label_minus_prose"][rel] = {}
        for o in OUTS:
            d = diff(qset, "label", "prose", tags, o)
            d["prose"] = share(qset, "prose", tags, o)
            d["label"] = share(qset, "label", tags, o)
            res["label_minus_prose"][rel][o] = d
            log(f"  {rel:<18}{len(qset):>5}  {o:<8} {d['prose']:>6.1f}% {d['label']:>6.1f}%  "
                f"{d['est']:+5.1f} [{d['lo']:+.1f}, {d['hi']:+.1f}]"
                f"{'':<8} {L.fmt_p(d['p'])}")

    # ---- 2. split by whether the label names the answer
    log("\n" + "=" * 78)
    log("2. THE SAME, SPLIT BY WHETHER THE WHOLE LABEL NAMES THE ANSWER (correct answers)")
    log("=" * 78)
    for rel in RELS:
        res["by_label_names"][rel] = {}
        for flag, lab in ((True, "names it"), (False, "silent")):
            qset = [q for q in sets[rel] if lab_named[q] is flag]
            if not qset:
                continue
            d = diff(qset, "label", "prose", tags)
            d["prose"] = share(qset, "prose", tags, "correct")
            d["label"] = share(qset, "label", tags, "correct")
            res["by_label_names"][rel][lab] = d
            log(f"  {rel:<18} label {lab:<9} n={len(qset):>4}  prose {d['prose']:5.1f}%  "
                f"label {d['label']:5.1f}%  {d['est']:+5.1f} [{d['lo']:+.1f}, {d['hi']:+.1f}]  "
                f"p={L.fmt_p(d['p'])}")
        k = sum(lab_named[q] is True for q in sets[rel])
        res["by_label_names"][rel]["share_named"] = 100 * k / max(1, len(sets[rel]))
        log(f"  {'':<18} the label names the answer for {k} of {len(sets[rel])} questions "
            f"({100 * k / max(1, len(sets[rel])):.1f}%)")

    # ---- 3. per model, exact McNemar
    log("\n" + "=" * 78)
    log("3. PER MODEL: LABEL VS. PROSE ON ALL CONTRAINDICATION QUESTIONS (exact McNemar)")
    log("=" * 78)
    log(f"  {'model':<28}{'n':>5} {'closed':>8} {'prose':>7} {'label':>7} {'diff':>7}  "
        f"{'label only':>10} {'prose only':>10}  p")
    for t in tags:
        res["per_model"][t] = {}
        for rel in RELS:
            qset = sets[rel]
            b = sum(outc(t, q, "label") == "correct" and outc(t, q, "prose") != "correct"
                    for q in qset)
            c = sum(outc(t, q, "prose") == "correct" and outc(t, q, "label") != "correct"
                    for q in qset)
            row = {"n": len(qset), "closed": share(qset, "closed", [t], "correct"),
                   "prose": share(qset, "prose", [t], "correct"),
                   "label": share(qset, "label", [t], "correct"),
                   "label_only": b, "prose_only": c, "p_mcnemar": L.mcnemar_exact(b, c),
                   "decline_prose": share(qset, "prose", [t], "abstain"),
                   "decline_label": share(qset, "label", [t], "abstain")}
            res["per_model"][t][rel] = row
            if rel == "contraindication":
                log(f"  {t:<28}{row['n']:>5} {row['closed']:>7.1f}% {row['prose']:>6.1f}% "
                    f"{row['label']:>6.1f}% {row['label'] - row['prose']:>+6.1f}  {b:>10} {c:>10}  "
                    f"{L.fmt_p(row['p_mcnemar'])}")

    # ---- 4. policies
    log("\n" + "=" * 78)
    log("4. POLICIES (pooled models; difference in correct answers is against 'prose')")
    log("=" * 78)
    rows_csv = []
    for sname in ("contraindication", "indication", "all"):
        qset = sets[sname]
        res["policies"][sname] = {}
        log(f"\n  {sname} questions, n={len(qset)}")
        log(f"  {'policy':<17} {'correct':>8} {'wrong':>7} {'decline':>8} {'answered':>9} "
            f"{'right when':>11}   correct vs. prose [95% CI]       p")
        log(f"  {'':<17} {'':>8} {'':>7} {'':>8} {'':>9} {'answered':>11}")
        for pol in POLICIES:
            sh = {o: share(qset, pol, tags, o) for o in OUTS}
            answered = sh["correct"] + sh["wrong"]
            sel = 100 * sh["correct"] / answered if answered else float("nan")
            d = diff(qset, pol, "prose", tags) if pol != "prose" else None
            dw = diff(qset, pol, "prose", tags, "wrong") if pol != "prose" else None
            res["policies"][sname][pol] = {**sh, "answered": answered, "selective_acc": sel,
                                           "vs_prose_correct": d, "vs_prose_wrong": dw}
            tail = (f"{d['est']:+5.1f} [{d['lo']:+.1f}, {d['hi']:+.1f}]{'':<10}{L.fmt_p(d['p'])}"
                    if d else "reference")
            log(f"  {pol:<17} {sh['correct']:>7.1f}% {sh['wrong']:>6.1f}% {sh['abstain']:>7.1f}% "
                f"{answered:>8.1f}% {sel:>10.1f}%   {tail}")
            rows_csv.append({"questions": sname, "n": len(qset), "policy": pol,
                             "correct": round(sh["correct"], 2), "wrong": round(sh["wrong"], 2),
                             "decline": round(sh["abstain"], 2),
                             "selective_accuracy": round(sel, 2),
                             "diff_correct_vs_prose": round(d["est"], 2) if d else "",
                             "ci_lo": round(d["lo"], 2) if d else "",
                             "ci_hi": round(d["hi"], 2) if d else "",
                             "p": d["p"] if d else ""})
    log("\n  'oracle' needs to know whether the label names the answer; it bounds what")
    log("  routing can reach and is not a deployable policy.")

    L.write_csv(os.path.join(out, "e2_policies.csv"), rows_csv)
    L.write_json(os.path.join(out, "e2_routing.json"), res)

    # ---- figure
    plt = L.style()
    fig = routing_fig(plt, res)
    L.save(fig, "e2_routing")
    plt.close(fig)
    log(f"\nwrote {os.path.relpath(out, L.ROOT)}/e2_routing.json, e2_policies.csv, "
        f"figures/e2_routing")
    log.close()
    return res


def routing_fig(plt, res):
    col = {"correct": "#2E7D6B", "wrong": "#B23A48", "abstain": "#C9C9C9"}
    names = {"closed": "Closed book", "prose": "Prose passage", "label": "FDA label passage",
             "routed": "Routed by relation", "routed+fallback": "Label first, prose on decline",
             "prose+fallback": "Prose first, label on decline", "oracle": "Oracle routing"}
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.9), sharey=True)
    for ax, (sname, title, pols) in zip(axes, (
            ("contraindication", "Contraindication questions",
             ("closed", "prose", "label", "routed+fallback", "prose+fallback", "oracle")),
            ("all", "All questions",
             ("closed", "prose", "label", "routed", "routed+fallback", "prose+fallback",
              "oracle")))):
        P = res["policies"][sname]
        order = ("closed", "prose", "label", "routed", "routed+fallback", "prose+fallback",
                 "oracle")
        ys = {p: i for i, p in enumerate(reversed(order))}
        for p in pols:
            left = 0.0
            for o in ("correct", "wrong", "abstain"):
                ax.barh(ys[p], P[p][o], left=left, color=col[o], height=0.68,
                        edgecolor="white", linewidth=0.6,
                        label={"correct": "Correct", "wrong": "Wrong",
                               "abstain": "Declines"}[o] if p == pols[0] else None)
                if P[p][o] >= 9:
                    ax.text(left + P[p][o] / 2, ys[p], f"{P[p][o]:.0f}", ha="center",
                            va="center", fontsize=7.5,
                            color="white" if o != "abstain" else "#222222")
                left += P[p][o]
        if sname == "contraindication":
            ax.text(50, ys["routed"], "same as FDA label passage", ha="center", va="center",
                    fontsize=7.5, color=L.C_GREY, style="italic")
        ax.set_yticks(list(ys.values()))
        ax.set_yticklabels([names[p] for p in ys])
        ax.set_xlim(0, 100)
        ax.set_xlabel("Share of answers (%)")
        ax.set_title(title)
        ax.tick_params(axis="y", length=0)
    axes[0].legend(loc="lower center", bbox_to_anchor=(1.03, 1.12), ncol=3,
                   handlelength=1.2, columnspacing=1.4)
    fig.subplots_adjust(wspace=0.06)
    return fig


if __name__ == "__main__":
    main()
