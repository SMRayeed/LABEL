#!/usr/bin/env python3
"""Prompt templates for the closed-book probe (E3).

"paper" is the set of stems used in the submitted paper
(scripts/run_probe_cpu.py). The contraindication stem there is the only one
with a negation ("must not be given"), which is what Reviewer 3 points at.

The four added templates give every relation the SAME sentence frame, so the
relations differ by one word or one short phrase and none of them is negated.
"null" names no drug and no relation; it measures how likely each option is as
a disease name on its own, which is subtracted for the calibrated score.

In every stem {s} is the drug. The disease is never in the stem; the options
are the continuations being scored.
"""

REL_WORD = {"indication": "indication", "contraindication": "contraindication",
            "off-label use": "off-label use", "treats": "indication",
            "palliates": "palliative use"}

TEMPLATES = {
    "paper": {
        "indication": "{s} is a drug used to treat the disease called",
        "contraindication": "{s} is a drug that must not be given to patients who have",
        "off-label use": "{s} is a drug sometimes used off-label to treat",
        "treats": "{s} is a drug used to treat the disease called",
        "palliates": "{s} is a drug used to relieve the symptoms of",
    },
    # identical frame, the relation is one field
    "shared_frame": {r: "Drug: {s}\nRelation: " + w + "\nDisease:" for r, w in REL_WORD.items()},
    # identical sentence, the relation is one noun
    "noun_frame": {r: "A known " + w + " of the drug {s} is the disease called"
                   for r, w in REL_WORD.items()},
    # the clinical adjectives, no negation
    "clinical_term": {
        "indication": "{s} is indicated in patients who have",
        "contraindication": "{s} is contraindicated in patients who have",
        "off-label use": "{s} is used off-label in patients who have",
        "treats": "{s} is indicated in patients who have",
        "palliates": "{s} is used for symptom relief in patients who have",
    },
    # plain verbs, no negation
    "plain_verb": {
        "indication": "{s} is a drug that helps patients who have",
        "contraindication": "{s} is a drug that can harm patients who have",
        "off-label use": "{s} is a drug sometimes tried off-label in patients who have",
        "treats": "{s} is a drug that helps patients who have",
        "palliates": "{s} is a drug that eases symptoms in patients who have",
    },
    "null": {r: "The following is the name of a disease:" for r in REL_WORD},
}

NEW_TEMPLATES = ("shared_frame", "noun_frame", "clinical_term", "plain_verb")
PRETTY = {"paper": "Paper stems", "shared_frame": "Shared frame", "noun_frame": "Noun frame",
          "clinical_term": "Clinical term", "plain_verb": "Plain verb"}


def stem(template, relation, source):
    t = TEMPLATES[template].get(relation)
    if t is None:
        t = "{s} " + relation
    return t.format(s=source)
