#!/usr/bin/env python3
"""E3. The closed-book probe under several prompt templates. (Reviewer 3, point 3)

Scores the same five-option questions as scripts/run_probe_cpu.py: the same
edges, the same distractors (same seed, same sampling code), the same scoring
(mean log-probability per token of each option as a continuation of the stem,
no generation). Only the stem changes. See e3_templates.py for the stems.

One model load serves every template. Each scored question is appended to
<out>.cache.jsonl as it finishes, so a job that hits its time limit resumes
where it stopped when it is submitted again.

    python3 camera_ready/e3_probe_templates.py --edges p1_edges_d2.csv \\
        --model Qwen/Qwen2.5-7B-Instruct --threads 12 \\
        --templates shared_frame noun_frame clinical_term plain_verb null \\
        --relations indication contraindication --out e3_probe_Qwen2.5-7B-Instruct.csv

Output columns: id, relation, source, target, tier, template, correct,
gold (index of the true option), options, sum_lp and n_tok (per option; the
score is sum_lp / n_tok).

Needs torch and transformers (the pipeline's environment).
"""
import argparse
import csv
import json
import os
import random
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e3_templates as T  # noqa: E402

csv.field_size_limit(min(2**31 - 1, sys.maxsize))


def build_items(rows, choices, seed):
    """Exactly the option sampling of scripts/run_probe_cpu.py: distractors
    from the same relation, never a known partner of the drug, seed-driven.
    All rows take part, so the random stream matches the paper's run."""
    rng = random.Random(seed)
    pool = defaultdict(list)
    partners = defaultdict(set)
    for r in rows:
        pool[r["relation"]].append(r["target"])
        partners[(r["relation"], r["source"])].add(r["target"])
    pool = {k: sorted(set(v)) for k, v in pool.items()}
    items = []
    for r in rows:
        rel, src, tgt = r["relation"], r["source"], r["target"]
        cand = pool[rel]
        if len(cand) < choices + 2:
            continue
        bad = partners[(rel, src)]
        opts = [tgt]
        guard = 0
        while len(opts) < choices and guard < 200:
            guard += 1
            c = rng.choice(cand)
            if c not in bad and c not in opts:
                opts.append(c)
        if len(opts) < choices:
            continue
        order = list(range(len(opts)))
        rng.shuffle(order)
        items.append({"row": r, "options": [opts[i] for i in order], "gold": order.index(0)})
    return items


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--edges", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--model", default="")
    ap.add_argument("--templates", nargs="+", default=list(T.NEW_TEMPLATES) + ["null"])
    ap.add_argument("--relations", nargs="+", default=["indication", "contraindication"])
    ap.add_argument("--choices", type=int, default=5)
    ap.add_argument("--batch-size", type=int, default=10,
                    help="sequences per forward pass (one question is --choices sequences)")
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--limit", type=int, default=0, help="score only the first N questions")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--gpu", action="store_true")
    ap.add_argument("--dtype", choices=["float32", "bfloat16"], default="float32")
    ap.add_argument("--dry-run", action="store_true", help="print example prompts, no model")
    a = ap.parse_args()

    for t in a.templates:
        if t not in T.TEMPLATES:
            sys.exit(f"unknown template {t}; choose from {', '.join(T.TEMPLATES)}")
    if not os.path.exists(a.edges):
        sys.exit(f"missing {a.edges}")
    if not a.dry_run and not (a.out and a.model):
        sys.exit("--out and --model are required (or use --dry-run)")
    rows = list(csv.DictReader(open(a.edges, encoding="utf-8")))
    items = [it for it in build_items(rows, a.choices, a.seed)
             if it["row"]["relation"] in a.relations]
    if a.limit:
        items = items[:a.limit]
    if not items:
        sys.exit("no questions for those relations")
    print(f"{len(items):,} questions x {a.choices} options x {len(a.templates)} templates = "
          f"{len(items) * a.choices * len(a.templates):,} forward passes", file=sys.stderr)

    if a.dry_run:
        seen = set()
        for it in items:
            rel = it["row"]["relation"]
            if rel in seen:
                continue
            seen.add(rel)
            for t in a.templates:
                print(f"--- {t} / {rel}")
                print(T.stem(t, rel, it["row"]["source"]) + " [" +
                      " | ".join(it["options"]) + f"]   true: {it['options'][it['gold']]}")
        return

    cache = a.out + ".cache.jsonl"
    done = {}
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as fh:
            for line in fh:
                try:
                    t, qid, opts, s, n = json.loads(line)
                except (ValueError, TypeError):
                    continue
                done[(t, qid)] = (opts, s, n)
        print(f"resuming: {len(done):,} scored questions in {cache}", file=sys.stderr)

    todo = []
    for t in a.templates:
        for it in items:
            k = (t, it["row"]["id"])
            if k in done and done[k][0] == it["options"]:
                continue
            todo.append((t, it))

    if todo:
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except BaseException as e:                       # noqa: BLE001
            sys.exit(f"could not import torch/transformers: {type(e).__name__}: {e}")
        if a.threads:
            torch.set_num_threads(a.threads)
        device = "cuda" if (a.gpu and torch.cuda.is_available()) else "cpu"
        print(f"loading {a.model} on {device}, {torch.get_num_threads()} threads, {a.dtype}",
              file=sys.stderr)
        tok = AutoTokenizer.from_pretrained(a.model)
        if tok.pad_token is None:
            tok.pad_token = tok.eos_token
        try:
            model = AutoModelForCausalLM.from_pretrained(a.model, dtype=getattr(torch, a.dtype))
        except TypeError:
            model = AutoModelForCausalLM.from_pretrained(a.model,
                                                         torch_dtype=getattr(torch, a.dtype))
        model = model.to(device).eval()
        pad = tok.pad_token_id

        # tokenize once; shortest questions first so batches pad little
        enc = []
        for t, it in todo:
            p_ids = tok(T.stem(t, it["row"]["relation"], it["row"]["source"]),
                        add_special_tokens=True)["input_ids"]
            conts = [tok(" " + o, add_special_tokens=False)["input_ids"] for o in it["options"]]
            enc.append((p_ids, conts))
        order = sorted(range(len(todo)), key=lambda i: len(enc[i][0]) + max(len(c) for c in enc[i][1]))
        per_batch = max(1, round(a.batch_size / a.choices))   # questions per forward pass
        fh = open(cache, "a", encoding="utf-8")
        t0 = time.time()
        try:
            with torch.no_grad():
                for b in range(0, len(order), per_batch):
                    idxs = order[b:b + per_batch]
                    seqs, spans = [], []
                    for i in idxs:
                        p_ids, conts = enc[i]
                        for c in conts:
                            seqs.append(p_ids + c)
                            spans.append((len(p_ids), len(c)))
                    width = max(len(s) for s in seqs)
                    ids = torch.full((len(seqs), width), pad, dtype=torch.long)
                    att = torch.zeros((len(seqs), width), dtype=torch.long)
                    for k, s in enumerate(seqs):         # right padding, as in the paper's run
                        ids[k, :len(s)] = torch.tensor(s, dtype=torch.long)
                        att[k, :len(s)] = 1
                    ids, att = ids.to(device), att.to(device)
                    lp = torch.log_softmax(model(input_ids=ids, attention_mask=att).logits.float(),
                                           dim=-1)
                    k = 0
                    for i in idxs:
                        t, it = todo[i]
                        sums, ns = [], []
                        for _ in it["options"]:
                            n_p, n_c = spans[k]
                            if n_c == 0:
                                sums.append(-1e30)
                                ns.append(1)
                            else:
                                pos = torch.arange(n_p, n_p + n_c, device=device)
                                tot = lp[k, pos - 1, ids[k, pos]].sum().item()
                                sums.append(round(tot, 5))
                                ns.append(n_c)
                            k += 1
                        done[(t, it["row"]["id"])] = (it["options"], sums, ns)
                        fh.write(json.dumps([t, it["row"]["id"], it["options"], sums, ns]) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                    n_done = min(b + per_batch, len(order))
                    if (b // per_batch) % 25 == 0 or n_done == len(order):
                        rate = n_done / max(1e-9, time.time() - t0)
                        print(f"  {n_done:,}/{len(order):,} questions, about "
                              f"{(len(order) - n_done) / max(rate, 1e-9) / 60:.0f} min left",
                              file=sys.stderr, flush=True)
        finally:
            fh.close()

    out_rows = []
    for t in a.templates:
        for it in items:
            got = done.get((t, it["row"]["id"]))
            if got is None:
                continue
            _opts, sums, ns = got
            sc = [s / n for s, n in zip(sums, ns)]
            pick = max(range(len(sc)), key=lambda j: sc[j])
            r = it["row"]
            out_rows.append({"id": r["id"], "relation": r["relation"], "source": r["source"],
                             "target": r["target"], "tier": r.get("tier", ""), "template": t,
                             "correct": int(pick == it["gold"]), "gold": it["gold"],
                             "options": json.dumps(it["options"]),
                             "sum_lp": json.dumps(sums), "n_tok": json.dumps(ns)})
    with open(a.out + ".part", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    os.replace(a.out + ".part", a.out)
    print(f"wrote {a.out}: {len(out_rows):,} rows")
    acc = defaultdict(list)
    for r in out_rows:
        if r["template"] != "null":
            acc[(r["template"], r["relation"])].append(r["correct"])
    for (t, rel), v in sorted(acc.items()):
        print(f"  {t:<14} {rel:<18} {100 * sum(v) / len(v):6.2f}%  n={len(v)}")


if __name__ == "__main__":
    main()
