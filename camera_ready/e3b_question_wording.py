#!/usr/bin/env python3
"""E3b. The harder questions with one parallel wording for both relations.

scripts/abstain_probe.py asks
    indication:        "Which disease is X used to treat?"
    contraindication:  "In patients with which disease must X not be given?"
so the two relations differ in sentence shape and only one is negated. This
wrapper runs the very same script (same questions, same sibling options, same
scoring) with
    indication:        "Which disease is an indication of X?"
    contraindication:  "Which disease is a contraindication of X?"

All arguments are passed through to abstain_probe.py. Use --conditions closed
and a new --out so the paper's runs are left untouched:

    cd work && python3 ../camera_ready/e3b_question_wording.py \\
        --scored me_bal_union.csv --wiki-cache wiki_cache --extra-text pubmed_cache \\
        --ancestors mondo_child_parent.csv --names-cache gbif_cache \\
        --per-band 150 --options 5 --distractors sibling --conditions closed \\
        --model Qwen/Qwen2.5-7B-Instruct --threads 12 --batch-size 4 --seed 0 \\
        --out abstain_Qwen2.5-7B-Instruct_parallel.csv
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import abstain_probe as ap  # noqa: E402

ap.QUESTIONS["indication"] = "Which disease is an indication of {s}?"
ap.QUESTIONS["contraindication"] = "Which disease is a contraindication of {s}?"

if __name__ == "__main__":
    ap.main()
