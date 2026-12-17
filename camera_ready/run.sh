#!/bin/bash
# Camera-ready experiments for the W3PHIAI-27 reviews. Unzip into the root of
# the LABEL repository (next to run_all.sh), then run from there.
#
#   bash camera_ready/run.sh all       login node: E1, E2, E4 now (about a
#                                      minute, no model); E3 and E5 model jobs
#                                      to SLURM; E5 corpus counts in the
#                                      background; a final report job that
#                                      starts when the model jobs end
#   bash camera_ready/run.sh status    what is done, what is queued
#   bash camera_ready/run.sh report    rebuild every table, figure and
#                                      SUMMARY.md from whatever has finished
#   bash camera_ready/run.sh pack      results/camera_ready -> one .tgz to share
#
#   One experiment at a time:
#   bash camera_ready/run.sh analysis  E1 edge counts, E2 routing, E4 warnings
#   bash camera_ready/run.sh e1 | e2 | e4
#   bash camera_ready/run.sh e3        prompt templates (SLURM)
#   bash camera_ready/run.sh e5        OLMo-2 pre-training data (API + SLURM)
#
#   --local   run model jobs in this shell instead of SLURM
#   --smoke   the same on the synthetic fixture of `bash run_all.sh --smoke`
#
# Everything resumes: run the same command again after an interruption.
# Settings: camera_ready/cr_config.sh (models, templates, GPU, API).

set -uo pipefail
CR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$CR")"
for f in config.sh lib/common.sh pipeline.sh scripts/abstain_probe.py; do
    [[ -f "$ROOT/$f" ]] || { echo "STOP: $ROOT/$f not found. Unzip camera_ready/ into the root of the LABEL repository." >&2; exit 1; }
done
# shellcheck disable=SC1091
source "$ROOT/config.sh"
# shellcheck disable=SC1091
[[ -f "$ROOT/config_extend.sh" ]] && source "$ROOT/config_extend.sh"
# shellcheck disable=SC1091
source "$ROOT/lib/common.sh"
# shellcheck disable=SC1091
source "$ROOT/pipeline.sh"        # time_for, is_xl (functions only)
# shellcheck disable=SC1091
source "$CR/cr_config.sh"

MODE="slurm"; SMOKE=0; ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --local) MODE="local" ;;
        --smoke) SMOKE=1; MODE="local" ;;
        -h|--help) sed -n '2,26p' "$0"; exit 0 ;;
        *) ARGS+=("$1") ;;
    esac
    shift
done
export SMOKE
CMD="${ARGS[0]:-}"
[[ -z "$CMD" ]] && { sed -n '2,26p' "$0"; exit 0; }

if [[ "$SMOKE" == "1" ]]; then BASE="$ROOT/smoke"; else BASE="$ROOT"; fi
WORK="${WORK:-$BASE/work}"; RES="${RES:-$BASE/results}"; LOGS="${LOGS:-$BASE/logs}"
SCR="$ROOT/scripts"
CR_OUT="${CR_OUT:-$RES/camera_ready}"
mkdir -p "$WORK/done" "$CR_OUT/logs" "$CR_OUT/csv" "$CR_OUT/figures" "$LOGS"
export WORK RES LOGS CR_OUT
export CR_WORK="$WORK"

if [[ "$SMOKE" == "1" ]]; then
    [[ -d "$BASE/tiny_model_a" && -s "$WORK/matched_edges.csv" ]] \
        || die "no smoke fixture; run first: bash run_all.sh --smoke"
    E3_MODELS="$BASE/tiny_model_a $BASE/tiny_model_b"
    E3_RERUN_PAPER="$BASE/tiny_model_a $BASE/tiny_model_b"
    E3_GPU_MODELS=""; E3B_MODELS="$BASE/tiny_model_b"; E5_MODEL="$BASE/tiny_model_b"
    PER_BAND=10; CPUS=2
fi

setup_env

# A file the experiments read: taken from work/ when the full run is there,
# otherwise copied in from the per-edge files shipped with the repository.
need_file () {
    local f="$1" d
    have "$WORK/$f" && return 0
    for d in "$ROOT/results/csv" "$ROOT/derived_data/primekg" "$ROOT/derived_data/hetionet"; do
        if [[ "$SMOKE" != "1" && -s "$d/$f" ]]; then cp "$d/$f" "$WORK/$f"; log "copied $f into work/"; return 0; fi
    done
    return 1
}

cpy () { ( cd "$ROOT" && "$PY" "$CR/$1" "${@:2}" ); }

is_e3_gpu () { [[ " $E3_GPU_MODELS " == *" $1 "* ]]; }
gflags_for () { if [[ "${USE_GPU:-0}" == "1" ]]; then echo "--gpu --dtype bfloat16"; fi; }

# ------------------------------------------------------------------ tasks
run_task () {      # run_task KIND MODEL   (inside a job, or directly with --local)
    local kind="$1" model="${2:-}" tag th="${SLURM_CPUS_PER_TASK:-$CPUS}"
    tag="$(tag_of "${model:-none}")"
    local marker="$WORK/done/cr_${kind}_${tag}.ok"
    [[ -f "$marker" ]] && { log "have $kind $tag"; return 0; }
    local lg="$CR_OUT/logs/${kind}_${tag}.log"
    # shellcheck disable=SC2046
    case "$kind" in
        e3)
            offline_models
            need_file p1_edges_d2.csv || die "p1_edges_d2.csv not found"
            local tpl="$E3_TEMPLATES"
            [[ " $E3_RERUN_PAPER " == *" $model "* ]] && tpl="paper $tpl"
            log "E3 probe  $model  templates: $tpl  threads $th $(gflags_for)"
            # shellcheck disable=SC2086
            ( cd "$WORK" && "$PY" "$CR/e3_probe_templates.py" --edges p1_edges_d2.csv \
                --model "$model" --templates $tpl --relations indication contraindication \
                --threads "$th" --seed "$SEED" --out "e3_probe_${tag}.csv" $(gflags_for) ) \
                >> "$lg" 2>&1 || { warn "E3 $tag stopped; see $lg"; return 1; } ;;
        e3b)
            offline_models
            log "E3b parallel wording  $model"
            ( cd "$WORK" && "$PY" "$CR/e3b_question_wording.py" --scored me_bal_union.csv \
                --wiki-cache wiki_cache --extra-text pubmed_cache \
                --ancestors mondo_child_parent.csv --names-cache gbif_cache \
                --per-band "$PER_BAND" --options 5 --distractors sibling \
                --conditions closed --model "$model" --threads "$th" --batch-size 4 \
                --seed "$SEED" --out "abstain_${tag}_parallel.csv" $(gflags_for) ) \
                >> "$lg" 2>&1 || { warn "E3b $tag stopped; see $lg"; return 1; } ;;
        e5probe)
            offline_models
            need_file matched_edges.csv || die "matched_edges.csv not found"
            log "E5 probe  $model  templates: $E5_TEMPLATES"
            # shellcheck disable=SC2086
            ( cd "$WORK" && "$PY" "$CR/e3_probe_templates.py" --edges matched_edges.csv \
                --model "$model" --templates $E5_TEMPLATES --relations indication contraindication \
                --threads "$th" --seed "$SEED" --out "e5_probe_${tag}.csv" $(gflags_for) ) \
                >> "$lg" 2>&1 || { warn "E5 probe $tag stopped; see $lg"; return 1; } ;;
        e5counts)
            need_file matched_edges.csv || die "matched_edges.csv not found"
            local nc=()
            [[ -d "$WORK/gbif_cache" ]] && nc=(--names-cache "$WORK/gbif_cache")
            log "E5 counts  index $E5_INDEX  window $E5_WINDOW"
            "$PY" "$CR/e5_pretrain_counts.py" --edges "$WORK/matched_edges.csv" "${nc[@]}" \
                --api "$E5_API" --index "$E5_INDEX" --window "$E5_WINDOW" \
                --workers "$E5_WORKERS" --out "$WORK/e5_pretrain_counts.csv" \
                >> "$lg" 2>&1 || { warn "E5 counts stopped; see $lg (run 'bash camera_ready/run.sh e5' again to continue)"; return 1; } ;;
        *) die "unknown task $kind" ;;
    esac
    touch "$marker"
    log "done $kind $tag"
}

# cr_submit NAME TIME DEP MODEL CMD -> job id; DEP is an afterany dependency
cr_submit () {
    local name="$1" time="$2" dep="$3" model="$4"; shift 4
    local depflag=()
    [[ -n "$dep" ]] && depflag=(--dependency="afterany:$dep")
    if [[ -n "$model" ]] && is_e3_gpu "$model"; then
        sbatch --parsable --account="$ACCOUNT" --partition="$GPU_PARTITION" \
            --gpus-per-node=1 --cpus-per-task=8 --mem=64G --time="$TIME_GPU" \
            --job-name="$name" --output="$LOGS/%x_%j.out" "${depflag[@]}" --chdir="$ROOT" \
            --wrap="ENV_DIR=$GPU_ENV_DIR TORCH_INDEX=$GPU_TORCH_INDEX USE_GPU=1 $*"
    else
        sbatch --parsable --account="$ACCOUNT" --partition="$PARTITION" \
            --cpus-per-task="$CPUS" --mem-per-cpu="$MEM_PER_CPU" --time="$time" \
            --job-name="$name" --output="$LOGS/%x_%j.out" "${depflag[@]}" --chdir="$ROOT" \
            --wrap="$*"
    fi
}

LAST_IDS=()
# launch KIND MODEL: run now (--local) or submit a chain of jobs
launch () {
    local kind="$1" model="$2" tag n i jid prev=""
    tag="$(tag_of "$model")"
    if [[ -f "$WORK/done/cr_${kind}_${tag}.ok" ]]; then log "have $kind $tag"; return 0; fi
    if [[ "$MODE" != "slurm" ]]; then
        run_task "$kind" "$model"
        return $?
    fi
    if command -v squeue >/dev/null 2>&1 && squeue -h -u "$USER" -n "cr_${kind}_${tag}" 2>/dev/null | grep -q .; then
        log "already queued: $kind $tag"
        return 0
    fi
    n="$CR_CHAIN"; is_xl "$model" && ! is_e3_gpu "$model" && n="$CR_CHAIN_XL"
    for ((i = 1; i <= n; i++)); do
        jid=$(cr_submit "cr_${kind}_${tag}" "$(time_for "$model")" "$prev" "$model" \
              "bash $CR/run.sh _task $kind $model") || die "sbatch failed"
        prev="$jid"
    done
    LAST_IDS+=("$prev")
    log "submitted $kind $tag: $n chained jobs, last job $prev ($(time_for "$model") each)"
}

do_analysis () {
    local rc=0
    for s in "$@"; do
        case "$s" in
            e1) log "E1 edge counts and the Hetionet control"; cpy e1_edgecount.py > /dev/null || rc=1 ;;
            e2) log "E2 routing over all routed questions";    cpy e2_routing.py > /dev/null || rc=1 ;;
            e4) log "E4 formal contraindications vs. warnings"; cpy e4_strict_broad.py > /dev/null || rc=1
                cpy e4b_label_sections.py > /dev/null || true ;;
        esac
    done
    [[ $rc -eq 0 ]] || warn "an analysis script failed; rerun it directly to see the error, e.g. $PY $CR/e1_edgecount.py"
    return $rc
}

do_report () {
    do_analysis e1 e2 e4
    cpy e3_report.py > /dev/null || warn "e3_report failed"
    cpy e5_report.py > /dev/null || warn "e5_report failed"
    local f
    for f in "$WORK"/e3_probe_*.csv "$WORK"/e5_probe_*.csv "$WORK"/e5_pretrain_counts.csv \
             "$WORK"/abstain_*_parallel.csv; do
        [[ -s "$f" ]] && cp "$f" "$CR_OUT/csv/"
    done
    cpy cr_summary.py || warn "summary failed"
    log "tables and figures are in $CR_OUT ; start with $CR_OUT/SUMMARY.md"
}

do_e3 () {
    need_file p1_edges_d2.csv || die "p1_edges_d2.csv not found in work/ or results/csv"
    if [[ "$SMOKE" != "1" ]] && has_network; then
        # shellcheck disable=SC2086
        fetch_models $E3_MODELS
    fi
    local m
    for m in $E3_MODELS; do launch e3 "$m"; done
    if [[ -d "$WORK/wiki_cache" && -s "$WORK/me_bal_union.csv" ]]; then
        for m in $E3B_MODELS; do launch e3b "$m"; done
    else
        log "E3b skipped: it needs work/wiki_cache from the full pipeline run"
    fi
}

do_e5 () {
    need_file matched_edges.csv || die "matched_edges.csv not found in work/ or results/csv"
    if [[ ! -f "$WORK/done/cr_e5counts_none.ok" ]]; then
        if [[ "$SMOKE" == "1" && "$E5_API" == https://api.infini-gram.io/* ]]; then
            log "E5 counts skipped in the smoke test (no network)"
        elif [[ -f "$WORK/done/cr_e5counts.pid" ]] && kill -0 "$(cat "$WORK/done/cr_e5counts.pid")" 2>/dev/null; then
            log "E5 counts are already running (pid $(cat "$WORK/done/cr_e5counts.pid"))"
        elif [[ "$MODE" == "slurm" ]]; then
            nohup bash "$CR/run.sh" _task e5counts > "$CR_OUT/logs/e5counts_nohup.log" 2>&1 &
            echo $! > "$WORK/done/cr_e5counts.pid"
            log "E5 counts started in the background on this node (pid $!); log: $CR_OUT/logs/e5counts_none.log"
        else
            run_task e5counts || true
        fi
    else
        log "have e5counts"
    fi
    if [[ "$SMOKE" != "1" ]] && has_network; then fetch_models "$E5_MODEL"; fi
    launch e5probe "$E5_MODEL"
}

submit_report_job () {
    [[ "$MODE" == "slurm" && ${#LAST_IDS[@]} -gt 0 ]] || return 0
    local dep jid
    dep="$(IFS=:; echo "${LAST_IDS[*]}")"
    jid=$(cr_submit "cr_report" "$CR_TIME_REPORT" "$dep" "" "bash $CR/run.sh --local report") \
        || die "sbatch failed"
    log "submitted the report job $jid; it starts when the model jobs end"
}

do_status () {
    local m t k
    echo "results: $CR_OUT"
    for k in e1_edgecount e2_routing e4_strict_broad e4b_label_sections e3_templates e5_pretraining; do
        if [[ -s "$CR_OUT/$k.json" ]]; then echo "  have     $k"; else echo "  missing  $k"; fi
    done
    echo "model tasks:"
    for m in $E3_MODELS; do t="$(tag_of "$m")"
        if [[ -f "$WORK/done/cr_e3_$t.ok" ]]; then echo "  done     e3 $t"
        else echo "  pending  e3 $t   ($(wc -l < "$WORK/e3_probe_$t.csv.cache.jsonl" 2>/dev/null || echo 0) questions scored)"; fi
    done
    for m in $E3B_MODELS; do t="$(tag_of "$m")"
        if [[ -f "$WORK/done/cr_e3b_$t.ok" ]]; then echo "  done     e3b $t"; else echo "  pending  e3b $t"; fi
    done
    t="$(tag_of "$E5_MODEL")"
    if [[ -f "$WORK/done/cr_e5probe_$t.ok" ]]; then echo "  done     e5probe $t"
    else echo "  pending  e5probe $t   ($(wc -l < "$WORK/e5_probe_$t.csv.cache.jsonl" 2>/dev/null || echo 0) questions scored)"; fi
    if [[ -f "$WORK/done/cr_e5counts_none.ok" ]]; then echo "  done     e5counts"
    else echo "  pending  e5counts   ($(wc -l < "$WORK/e5_pretrain_counts.csv.cache.jsonl" 2>/dev/null || echo 0) API answers saved)"; fi
    if command -v squeue >/dev/null 2>&1; then
        echo "queue:"; squeue -u "$USER" -o "  %.10i %.28j %.8T %.10M %.20E" 2>/dev/null | grep -E "JOBID|cr_" || true
    fi
}

case "$CMD" in
    _task)    run_task "${ARGS[1]}" "${ARGS[2]:-}" ;;
    e1|e2|e4) do_analysis "$CMD"; cpy cr_summary.py > /dev/null; log "see $CR_OUT" ;;
    analysis) do_analysis e1 e2 e4; cpy cr_summary.py > /dev/null; log "see $CR_OUT/SUMMARY.md" ;;
    e3)       do_e3; submit_report_job; [[ "$MODE" == "slurm" ]] || do_report ;;
    e5)       do_e5; submit_report_job; [[ "$MODE" == "slurm" ]] || do_report ;;
    all)
        do_analysis e1 e2 e4
        do_e3
        do_e5
        submit_report_job
        if [[ "$MODE" == "slurm" ]]; then
            cpy cr_summary.py > /dev/null
            log "E1, E2 and E4 are finished: $CR_OUT/SUMMARY.md"
            log "E3 and E5 are queued. Follow them with: bash camera_ready/run.sh status"
            log "When the queue is empty: bash camera_ready/run.sh report && bash camera_ready/run.sh pack"
        else
            do_report
        fi ;;
    report)   do_report ;;
    status)   do_status ;;
    pack)
        do_report
        out="$BASE/label_camera_ready_results_$(date +%Y%m%d).tgz"
        tar -czf "$out" -C "$(dirname "$CR_OUT")" "$(basename "$CR_OUT")"
        log "packed $out ($(du -h "$out" | cut -f1))" ;;
    *) die "unknown command $CMD (see bash camera_ready/run.sh --help)" ;;
esac
