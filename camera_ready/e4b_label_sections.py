#!/usr/bin/env python3
"""E4b. Which section of the FDA label names each fact.

Needs the label texts (work/label_cache) and the name cache (work/gbif_cache),
so it runs only where the full pipeline has run. Same matcher as
scripts/label_coverage.py (exact name and alternative names, tiers 0 to 2).

For every fact of a drug with a label it records whether the disease is named
in the Contraindications section, in the warning sections (Boxed Warning,
Warnings, Warnings and Precautions, Precautions), in Indications and Usage, or
only elsewhere in the label (Adverse Reactions, Use in Specific Populations,
Clinical Pharmacology and so on).

    python3 camera_ready/e4b_label_sections.py

Writes results/camera_ready/e4b_label_sections.{txt,json}.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import cr_lib as L  # noqa: E402


def main():
    out = L.out_dir()
    log = L.Tee(os.path.join(out, "e4b_label_sections.txt"))
    log("E4b. WHICH SECTION OF THE FDA LABEL NAMES THE FACT")
    work = L.work_dir()
    labels_dir, names_dir = os.path.join(work, "label_cache"), os.path.join(work, "gbif_cache")
    if not (os.path.isdir(labels_dir) and os.path.isdir(names_dir)):
        log(f"skipped: needs {labels_dir} and {names_dir} (present after the full pipeline run)")
        log.close()
        return None
    from name_tiers import climb, hit_tiers, load_ancestors, read_names, tier_sets
    from fetch_labels import safe

    anc = load_ancestors(L.find("mondo_child_parent.csv"))
    rows = L.read_csv("matched_edges.csv")

    def named(text, sets):
        if not text:
            return False
        h = hit_tiers(text, sets)
        return bool(h[0] or h[1] or h[2])

    cache, res = {}, {}
    tallies = {}
    for r in rows:
        d = r["source"]
        if d not in cache:
            p = os.path.join(labels_dir, safe(d) + ".json")
            rec = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}
            cache[d] = rec if rec.get("found") else None
        lab = cache[d]
        if lab is None:
            continue
        n = dict(read_names(names_dir, "redir", r["target"]) or {"synonyms": [], "vernacular": []})
        n["synonyms"] = []
        n["ancestors"] = climb(r["target"], anc, 2)
        sets = tier_sets(r["target"], n)
        f = {"full": named(lab.get("full", ""), sets),
             "contra": named(lab.get("contraindications", ""), sets),
             "warn": named(lab.get("warnings", ""), sets),
             "ind": named(lab.get("indications", ""), sets)}
        t = tallies.setdefault(r["relation"], {"n": 0, "full": 0, "contra": 0, "warn": 0, "ind": 0,
                                               "contra_or_warn": 0, "elsewhere_only": 0,
                                               "warn_not_contra": 0})
        t["n"] += 1
        for k in ("full", "contra", "warn", "ind"):
            t[k] += f[k]
        t["contra_or_warn"] += f["contra"] or f["warn"]
        t["warn_not_contra"] += f["warn"] and not f["contra"]
        t["elsewhere_only"] += f["full"] and not (f["contra"] or f["warn"] or f["ind"])

    log(f"drugs with a label: {sum(v is not None for v in cache.values())} of {len(cache)}")
    log(f"\n  {'relation':<18}{'n':>6} {'whole label':>12} {'Contraind.':>11} {'warning':>9} "
        f"{'Indications':>12} {'elsewhere':>10}")
    log(f"  {'':<18}{'':>6} {'':>12} {'section':>11} {'sections':>9} {'and Usage':>12} {'only':>10}")
    for rel, t in sorted(tallies.items()):
        n = t["n"]
        res[rel] = {k: (v if k == "n" else {"k": v, "pct": 100 * v / n}) for k, v in t.items()}
        log(f"  {rel:<18}{n:>6} {100 * t['full'] / n:>11.2f}% {100 * t['contra'] / n:>10.2f}% "
            f"{100 * t['warn'] / n:>8.2f}% {100 * t['ind'] / n:>11.2f}% "
            f"{100 * t['elsewhere_only'] / n:>9.2f}%")
        if t["full"]:
            log(f"  {'':<18} of the {t['full']} facts the label names: Contraindications section "
                f"{100 * t['contra'] / t['full']:.1f}%, warning sections but not Contraindications "
                f"{100 * t['warn_not_contra'] / t['full']:.1f}%, elsewhere only "
                f"{100 * t['elsewhere_only'] / t['full']:.1f}%")
    L.write_json(os.path.join(out, "e4b_label_sections.json"), res)
    log(f"\nwrote {os.path.relpath(out, L.ROOT)}/e4b_label_sections.json")
    log.close()
    return res


if __name__ == "__main__":
    main()
