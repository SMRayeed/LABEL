#!/usr/bin/env python3
"""E5a. How often OLMo-2's pre-training data names each drug-disease fact.

OLMo-2 is the one model in the paper whose pre-training corpus is public and
searchable. The infini-gram API (https://infini-gram.readthedocs.io/en/latest/api.html)
serves exact n-gram counts and co-occurrence counts over olmo-mix-1124, the
pre-training mix of OLMo-2 (index v4_olmo-mix-1124_llama, about 3 billion
documents). This turns the paper's corpus-to-model link from a correlation
across corpora into a measurement on the model's own training text.

For every fact of the drug-matched sample (574 drugs, 3 indications and
3 contraindications each) this script asks the API for:
  n_drug      occurrences of the drug name
  n_disease   occurrences of the disease name (and up to two alternative names)
  n_cooc      places where the drug name and a disease name occur within
              --window tokens of each other (a CNF "AND" query)

Counts are case sensitive in the index, so each name is queried as written and
with the first letter capitalized or lowered. The API estimates a co-occurrence
count from a sample when a name is very frequent; the "approx" flag it returns
is kept in the output.

Needs outbound network (run it on a login node). Standard library only.
Every answer is appended to <out>.cache.jsonl, so an interrupted run resumes.

    python3 camera_ready/e5_pretrain_counts.py --edges work/matched_edges.csv \\
        --names-cache work/gbif_cache --out work/e5_pretrain_counts.csv
"""
import argparse
import csv
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

csv.field_size_limit(min(2**31 - 1, sys.maxsize))
LOCK = threading.Lock()


def post(api, payload, tries=6, timeout=120):
    data = json.dumps(payload).encode("utf-8")
    wait = 2.0
    last = ""
    for _ in range(tries):
        try:
            req = urllib.request.Request(api, data=data,
                                         headers={"Content-Type": "application/json",
                                                  "User-Agent": "label-camera-ready/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code in (400, 404, 422):
                try:
                    return json.loads(e.read().decode("utf-8"))
                except Exception:                        # noqa: BLE001
                    return {"error": last}
        except Exception as e:                           # noqa: BLE001
            last = f"{type(e).__name__}: {e}"
        time.sleep(wait)
        wait = min(wait * 2, 60)
    return {"error": f"no answer after {tries} tries ({last})"}


def variants(name):
    """The name as written, plus the other case of its first letter."""
    n = re.sub(r"\s+", " ", name).strip()
    out = [n]
    if n and n[0].isalpha():
        alt = (n[0].lower() if n[0].isupper() else n[0].upper()) + n[1:]
        if alt != n:
            out.append(alt)
    return out


def disease_names(target, names_cache, max_alt):
    base = re.sub(r"\s*\((disease|disorder)\)\s*$", "", target).strip()
    names = [base]
    if names_cache:
        p = os.path.join(names_cache, "redir__" + re.sub(r"[^A-Za-z0-9_.-]", "_", target.strip())[:150] + ".json")
        if os.path.exists(p):
            try:
                rec = json.load(open(p, encoding="utf-8"))
                for v in rec.get("vernacular", []):
                    v = v.strip()
                    if len(v) >= 4 and v.lower() != base.lower() and "(" not in v \
                            and v.lower() not in [x.lower() for x in names]:
                        names.append(v)
            except (OSError, ValueError):
                pass
    names = [n for n in names if len(n) >= 4 and " AND " not in n and " OR " not in n]
    return names[:1 + max_alt]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--edges", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--names-cache", default="")
    ap.add_argument("--api", default="https://api.infini-gram.io/")
    ap.add_argument("--index", default="v4_olmo-mix-1124_llama")
    ap.add_argument("--window", type=int, default=100,
                    help="max token distance for a co-occurrence (API max_diff_tokens, 1 to 1000)")
    ap.add_argument("--max-clause-freq", type=int, default=500000,
                    help="above this many matches the API samples (1 to 500000)")
    ap.add_argument("--max-alt", type=int, default=2, help="alternative disease names to add")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    rows = [r for r in csv.DictReader(open(a.edges, encoding="utf-8"))
            if r["relation"] in ("indication", "contraindication")]
    if a.limit:
        rows = rows[:a.limit]

    # preflight: is the API reachable and does it know the index?
    pre = post(a.api, {"index": a.index, "query_type": "count", "query": "aspirin"}, tries=3,
               timeout=60)
    if "count" not in pre:
        sys.exit(f"the infini-gram API did not answer a test query on index {a.index}: "
                 f"{pre.get('error', pre)}\nThis step needs outbound network; on OSC run it on a "
                 f"login node. Index names: https://infini-gram.readthedocs.io/en/latest/api.html")
    print(f"API ok: index {a.index}, 'aspirin' occurs {pre['count']:,} times", flush=True)

    cache_path = a.out + ".cache.jsonl"
    cache = {}
    if os.path.exists(cache_path):
        for line in open(cache_path, encoding="utf-8"):
            try:
                k, v = json.loads(line)
                if "count" in v:
                    cache[k] = v
            except (ValueError, TypeError):
                continue
        print(f"resuming: {len(cache):,} answers in {cache_path}", flush=True)
    fh = open(cache_path, "a", encoding="utf-8")

    def ask(query, cnf):
        key = f"{a.index}|{a.window if cnf else 0}|{a.max_clause_freq if cnf else 0}|{query}"
        if key in cache:
            return cache[key]
        payload = {"index": a.index, "query_type": "count", "query": query}
        if cnf:
            payload.update({"max_diff_tokens": a.window, "max_clause_freq": a.max_clause_freq})
        v = post(a.api, payload)
        v = {k: v[k] for k in ("count", "approx", "error") if k in v}
        with LOCK:
            if "count" in v:
                cache[key] = v
                fh.write(json.dumps([key, v]) + "\n")
                fh.flush()
        return v

    def total(names):
        tot, approx, err = 0, False, ""
        for n in names:
            for form in variants(n):
                v = ask(form, False)
                if "count" in v:
                    tot += int(v["count"])
                    approx = approx or bool(v.get("approx"))
                else:
                    err = v.get("error", "error")
        return tot, approx, err

    def one(r):
        drug = variants(r["source"])
        dis = disease_names(r["target"], a.names_cache, a.max_alt)
        if not dis:
            return dict(r_id=r["id"], n_drug="", n_disease="", n_cooc="", cooc_approx="",
                        query="", error="disease name too short to query")
        n_drug, _ap1, e1 = total([r["source"]])
        n_dis, _ap2, e2 = total(dis)
        dforms = [f for n in dis for f in variants(n)]
        q = " OR ".join(drug) + " AND " + " OR ".join(dforms)
        v = ask(q, True)
        if "count" not in v:                   # retry with the exact names only
            q = " OR ".join(drug) + " AND " + " OR ".join(variants(dis[0]))
            v = ask(q, True)
        return dict(r_id=r["id"], n_drug=n_drug, n_disease=n_dis,
                    n_cooc=v.get("count", ""), cooc_approx=int(bool(v.get("approx"))) if "count" in v else "",
                    query=q, error=v.get("error", "") or e1 or e2)

    t0 = time.time()
    results = {}
    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as ex:
        for i, res in enumerate(ex.map(one, rows), 1):
            results[res["r_id"]] = res
            if i % 100 == 0 or i == len(rows):
                rate = i / max(1e-9, time.time() - t0)
                print(f"  {i:,}/{len(rows):,} facts, about {(len(rows) - i) / max(rate, 1e-9) / 60:.0f} "
                      f"min left", flush=True)
    fh.close()

    out_rows = []
    for r in rows:
        x = results[r["id"]]
        out_rows.append({"id": r["id"], "relation": r["relation"], "source": r["source"],
                         "target": r["target"], "n_drug": x["n_drug"], "n_disease": x["n_disease"],
                         "n_cooc": x["n_cooc"], "cooc_approx": x["cooc_approx"],
                         "window": a.window, "index": a.index, "query": x["query"],
                         "error": x["error"]})
    with open(a.out + ".part", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    os.replace(a.out + ".part", a.out)
    ok = [r for r in out_rows if r["n_cooc"] != ""]
    print(f"wrote {a.out}: {len(out_rows):,} facts, {len(ok):,} with a co-occurrence count, "
          f"{sum(1 for r in ok if r['cooc_approx'])} of them estimated by the API")
    for rel in ("indication", "contraindication"):
        v = [int(r["n_cooc"]) for r in ok if r["relation"] == rel]
        if v:
            print(f"  {rel:<17} co-occurs at least once: {100 * sum(x > 0 for x in v) / len(v):.1f}% "
                  f"of {len(v):,}")
    if len(ok) < len(out_rows):
        print(f"  {len(out_rows) - len(ok)} facts have no count yet; run the same command again "
              f"to retry them")
        sys.exit(3)


if __name__ == "__main__":
    main()
