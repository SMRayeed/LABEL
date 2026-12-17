# LABEL camera-ready experiments (W3PHIAI-27)

Five experiments that answer the three reviews. Unzip into the root of the
LABEL repository, next to `run_all.sh`, so the folder `camera_ready/` sits
beside `scripts/`.

```
cd /path/to/LABEL
unzip label_camera_ready.zip
bash camera_ready/run.sh all
```

That one command, on a login node:

1. runs E1, E2 and E4 at once (about a minute, no model, no network),
2. submits the E3 and E5 model jobs to SLURM with the account, partition and
   Python environment of `config.sh`,
3. starts the E5 corpus counts in the background (they need the network),
4. submits a report job that starts when the model jobs end and writes every
   table, figure and `results/camera_ready/SUMMARY.md`.

```
bash camera_ready/run.sh status    # what is done, what is queued
bash camera_ready/run.sh report    # rebuild tables and figures from what has finished
bash camera_ready/run.sh pack      # results/camera_ready -> label_camera_ready_results_<date>.tgz
```

Every step resumes. Running the same command again continues where it stopped.

## The experiments

| | Question | Reviewer | Needs | Output |
|---|---|---|---|---|
| E1 | Is the within-drug gap an edge-count artifact? Does the Hetionet control behave like the main effect? | R3.1 | per-edge CSVs | `e1_edgecount.txt`, `figures/e1_forest`, `figures/e1_ratio_bands` |
| E2 | What does routing to the FDA label gain over all routed questions, and with a policy that needs no knowledge of the answer? | R3.2 | per-question CSVs | `e2_routing.txt`, `figures/e2_routing` |
| E3 | Does the closed-book result hold when both relations get the same prompt frame? | R3.3 | 5 Qwen2.5 models, SLURM | `e3_templates.txt`, `figures/e3_templates` |
| E4 | How much of the contraindication coverage is formal contraindication and how much is warning? | R3.3, R1 | relation-check CSV | `e4_strict_broad.txt`, `figures/e4_strict_broad` |
| E5 | Does OLMo-2's own pre-training data show the asymmetry, and does exposure there account for what OLMo-2 answers? | future work in the paper | infini-gram API, OLMo-2 7B, SLURM | `e5_pretraining.txt`, `figures/e5_pretraining` |

### E1. Edge counts and the Hetionet control (`e1_edgecount.py`)

The same estimators on PrimeKG (Wikipedia, PubMed, both, whole FDA label) and
on Hetionet (Wikipedia):

- within-drug Mantel-Haenszel odds ratio with a Robins-Breslow-Greenland interval,
- conditional logistic regression with one intercept per drug and
  log(edge count of the drug in that relation); its relation term is the
  within-drug odds ratio at equal edge counts,
- pooled logistic regression with log(edge count), standard errors clustered by drug,
- the within-drug odds ratio restricted to drugs whose two edge counts are
  within a factor of 1.5,
- the within-drug odds ratio in bands of the drug's edge-count ratio,
- power of the within-drug test on each design, by simulation,
- prose against the whole FDA label on the same facts of the same drugs, as a
  ratio of odds ratios with a bootstrap interval over drugs. Edge counts are
  identical in both corpora, so this contrast is free of the edge-count confound.

### E2. Routing over all routed questions (`e2_routing.py`)

Label passage against prose passage on all 346 contraindication questions and
all 726 questions, with bootstrap intervals over drugs, a permutation p-value,
and an exact McNemar test per model. Policies: closed book, prose, label,
routed by relation, label first with prose on decline, prose first with label
on decline, and oracle routing as an upper bound.

### E3. Prompt templates (`e3_probe_templates.py`, `e3_report.py`)

The closed-book probe of the paper (same edges, same five options, same
scoring) under four added templates in which indication and contraindication
share one sentence frame and neither is negated, plus a calibrated score. The
stems are in `e3_templates.py`. For Qwen2.5-0.5B the paper's stems are rerun
as a check against the shipped probe output. E3b asks the harder questions
closed book with one parallel wording for both relations
(`e3b_question_wording.py`); it runs where `work/wiki_cache` exists.

### E4. Formal contraindications and warnings (`e4_strict_broad.py`)

Coverage and within-drug odds ratios under four definitions (named, formal or
warning, formal only, warning only), the composition of naming sentences by
the model judge and by the annotators, and the Contraindications section
against the whole label. `e4b_label_sections.py` adds the warning sections
where `work/label_cache` exists.

### E5. OLMo-2 pre-training data (`e5_pretrain_counts.py`, `e5_report.py`)

Counts, through the infini-gram API, of how often each drug and disease of the
3,444 matched facts co-occur within 100 tokens in `olmo-mix-1124`, the
pre-training mix of OLMo-2 (index `v4_olmo-mix-1124_llama`). OLMo-2 7B is then
probed closed book on the same 3,444 facts. The report gives the within-drug
odds ratio of co-occurrence, accuracy by co-occurrence band, and the share of
the indication/contraindication accuracy gap that co-occurrence accounts for.

## Compute

| Step | Where | Cost |
|---|---|---|
| E1, E2, E4 | login node | about one minute |
| E3, five Qwen2.5 sizes | SLURM, CPU, 12 cores | 30,000 short forward passes per model (36,000 for 0.5B); the 14B model is the long one |
| E3b, three 7 to 8B models | SLURM, CPU | 856 single forward passes per model |
| E5 probe, OLMo-2 7B | SLURM, CPU | 34,440 short forward passes |
| E5 counts | login node, background | about 12,000 API requests |

Model jobs are submitted as chains: each job continues from the saved answers
of the previous one, so a job that reaches its time limit loses nothing.
To run the 14B model on a GPU node instead:

```
E3_GPU_MODELS="Qwen/Qwen2.5-14B-Instruct" bash camera_ready/run.sh e3
```

All settings are in `cr_config.sh`.

## Inputs

Files are read from `work/` when the full pipeline run is there. On a fresh
clone the per-edge files shipped in `results/csv/` and `derived_data/` are
used, which is enough for E1, E2, E4, E3 and E5. E3b and E4b need the text
caches of the full run (`work/wiki_cache`, `work/label_cache`, `work/gbif_cache`).

Requirements: the pipeline's environment (`~/cpu_probe_env`: Python 3.9+,
torch, transformers, numpy, matplotlib). No other package.

## Outputs

Everything is written to `results/camera_ready/`:

```
SUMMARY.md                 every headline number in one page of tables
e1_edgecount.txt|json      e1_forest.csv
e2_routing.txt|json        e2_policies.csv
e3_templates.txt|json|csv
e4_strict_broad.txt|json   e4_definitions.csv   e4b_label_sections.txt|json
e5_pretraining.txt|json
figures/*.png, *.pdf
csv/                       per-question outputs of E3 and E5
logs/                      one log per model job
```

`expected/` in this folder holds the E1, E2 and E4 outputs computed from the
per-edge files shipped with the repository at commit c201e76. A run on the
same files reproduces them.

## Test without a cluster

```
bash run_all.sh --smoke
bash relcheck.sh --smoke quick && bash relcheck.sh --smoke submit && bash relcheck.sh --smoke report
bash camera_ready/run.sh --smoke all
```

runs every code path on the synthetic fixture with a tiny random model.
