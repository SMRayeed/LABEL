# Settings for the camera-ready experiments. Sourced by camera_ready/run.sh
# after config.sh and config_extend.sh, so SLURM account, partition, Python
# environment and model names come from there. Every value can also be set in
# the environment, e.g.  E3_GPU_MODELS="Qwen/Qwen2.5-14B-Instruct" bash camera_ready/run.sh e3

# ---------------------------------------------------------------- E3
# Closed-book probe under several prompt templates (see e3_templates.py).
E3_MODELS="${E3_MODELS:-Qwen/Qwen2.5-0.5B-Instruct Qwen/Qwen2.5-1.5B-Instruct Qwen/Qwen2.5-3B-Instruct Qwen/Qwen2.5-7B-Instruct Qwen/Qwen2.5-14B-Instruct}"
E3_TEMPLATES="${E3_TEMPLATES:-shared_frame noun_frame clinical_term plain_verb null}"
# The paper's stems are rerun for these models as a check against the shipped
# probe outputs. For the other models the shipped outputs are used as they are.
E3_RERUN_PAPER="${E3_RERUN_PAPER:-Qwen/Qwen2.5-0.5B-Instruct}"
# Models listed here run on a GPU node in bfloat16 (same switch as GPU_MODELS
# in config_extend.sh). Empty: everything on CPU in float32, like the paper.
E3_GPU_MODELS="${E3_GPU_MODELS:-${GPU_MODELS:-}}"
# E3b: the harder questions, closed book, with one parallel wording.
E3B_MODELS="${E3B_MODELS-$LARGE_MODEL allenai/OLMo-2-1124-7B-Instruct ibm-granite/granite-3.1-8b-instruct}"

# ---------------------------------------------------------------- E5
# OLMo-2 pre-training data through the infini-gram API (login node, network).
E5_MODEL="${E5_MODEL:-allenai/OLMo-2-1124-7B-Instruct}"
E5_INDEX="${E5_INDEX:-v4_olmo-mix-1124_llama}"
E5_API="${E5_API:-https://api.infini-gram.io/}"
E5_WINDOW="${E5_WINDOW:-100}"          # tokens between drug and disease
E5_WORKERS="${E5_WORKERS:-4}"          # parallel API requests
E5_TEMPLATES="${E5_TEMPLATES:-paper shared_frame}"

# ---------------------------------------------------------------- SLURM
# Every model job is submitted as a chain of CR_CHAIN jobs, each starting when
# the previous one ends. A job that finds its work done exits at once; a job
# that hit its time limit is continued by the next one from the saved answers.
CR_CHAIN="${CR_CHAIN:-3}"
CR_CHAIN_XL="${CR_CHAIN_XL:-5}"        # 14B-class models on CPU
CR_TIME_REPORT="${CR_TIME_REPORT:-00:30:00}"

# ---------------------------------------------------------------- figures
CR_FIG_FORMATS="${CR_FIG_FORMATS:-png pdf}"
export CR_FIG_FORMATS
