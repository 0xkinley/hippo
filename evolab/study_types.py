"""Study workflows shared by onboarding, the project journey, and analysis planning."""

DEFAULT = "lab_animal"
CLINICAL = "clinical_retrospective"

_STAGES = {
    "ask": {"name": "Ask", "help": "Define who or what you are studying and what you want to measure.",
            "output": "Confirmed question and search terms"},
    "know": {"name": "Know", "help": "Review the published evidence and find comparisons to investigate.",
             "output": "Evidence map and research opportunities"},
    "frame": {"name": "Frame", "help": "Choose which gap to study and turn it into a study brief.",
              "output": "Locked study brief"},
    "design": {"name": "Design", "help": "Choose the experiment that can answer your question.",
               "output": "Experiment design"},
    "simulate": {"name": "Simulate", "help": "Explore the range of outcomes before running an experiment.",
                 "output": "Simulation"},
    "analyse": {"name": "Analyse", "help": "Compare the measurements collected in your experiment.",
                "output": "Analysis of lab measurements"},
    "write": {"name": "Write", "help": "Bring the evidence, methods and findings into a manuscript.",
              "output": "Manuscript draft"},
}
_QUESTION_FIELDS = {
    "population": "Population or model", "exposure": "Exposure or intervention",
    "comparison": "Comparison group", "outcomes": "Outcomes to measure", "time_frame": "Time frame",
    "species": "Species", "strain": "Strain", "sex": "Sex",
}

STUDY_TYPES = {
    DEFAULT: {
        "name": "Lab experiment",
        "description": "Plan an animal experiment and explore its possible outcomes.",
        "available": True,
        "stages": _STAGES,
        "question_fields": _QUESTION_FIELDS,
        "vocabulary": {"experimental_units": "animals", "sample_size": "mice per group", "groups": "experimental groups"},
        "design_template": {
            "id": "animal_experiment",
            "fields": ("species", "strain", "sex", "age", "arms", "primary_outcome", "secondary_outcomes", "time_points",
                       "n_per_group", "randomisation", "blinding", "exclusions", "humane_endpoints"),
        },
        "reporting_checklist": {"id": "arrive_essential_10", "name": "ARRIVE 2.0 Essential 10"},
        "allowed_analyses": ("welch_t", "mann_whitney", "welch_anova_games_howell", "anova_tukey",
                             "factorial_anova", "linear_mixed_model", "blocked_linear_model",
                             "qpcr_delta_ct", "western_log_ratios"),
        "reviewer_rules": ("changed_primary_outcome", "below_planned_sample_size", "pseudoreplication",
                           "uncorrected_multiple_tests", "underpowered_null_claim", "tiny_effect",
                           "test_design_mismatch", "incomplete_arrive", "simulation_only_claim"),
        "simulate": True,
        "design_available": True,
        "analyse_available": True,
        "default_sensitive": False,
    },
    CLINICAL: {
        "name": "Study from patient records",
        "description": "Plan a retrospective chart review and compare outcomes with published evidence.",
        "available": True,
        "stages": {
            **_STAGES,
            "ask": {"name": "Ask", "help": "Describe the patients, exposure and outcomes you want to study.",
                    "output": "Confirmed question and search terms"},
            "know": {"name": "Know", "help": "Find published studies and datasets on your clinical question.",
                     "output": "Clinical evidence map"},
            "design": {"name": "Design", "help": "Set eligibility, study dates and definitions for your chart review.",
                       "output": "Chart-review protocol"},
            "simulate": {"name": "Expected results", "help": "Use published rates to contextualise your findings.",
                         "output": "Published rates for comparison"},
            "analyse": {"name": "Analyse", "help": "Compare outcomes across patient groups.",
                        "output": "Analysis of patient outcomes"},
            "write": {"name": "Write", "help": "Prepare a manuscript with the STROBE reporting checklist.",
                      "output": "Manuscript draft"},
        },
        "question_fields": {
            **{key: value for key, value in _QUESTION_FIELDS.items() if key not in ("species", "strain", "sex")},
            "population": "Patients or population", "exposure": "Exposure in the records",
        },
        "vocabulary": {"experimental_units": "patients", "sample_size": "patients", "groups": "patient groups"},
        "design_template": {
            "id": "retrospective_protocol",
            "fields": ("eligibility", "study_period", "exposure", "outcome", "comparison", "confounders",
                       "primary_analysis", "secondary_analyses", "ethics_approval", "consent_waiver"),
        },
        "reporting_checklist": {"id": "strobe", "name": "STROBE"},
        "allowed_analyses": ("wilson_incidence", "risk_ratio", "odds_ratio", "chi_square", "fisher_exact",
                             "logistic_regression", "paired_tests", "kaplan_meier", "missing_data_report"),
        "reviewer_rules": ("eligibility_unreported", "confounding_unaddressed", "missing_data_unreported",
                           "causal_claim_from_observational_data", "incomplete_strobe"),
        "simulate": False,
        "design_available": True,
        "analyse_available": True,
        "default_sensitive": True,
    },
    "survey_population": {
        "name": "Survey / population study",
        "description": "Study a population with questionnaires or survey data.",
        "available": False,
    },
    "prospective_clinical": {
        "name": "Prospective clinical study",
        "description": "Follow participants and record outcomes over time.",
        "available": False,
    },
}


def get(study_type):
    if not isinstance(study_type, str) or study_type not in STUDY_TYPES:
        raise ValueError("Choose a recognised study type.")
    config = STUDY_TYPES[study_type]
    if not config["available"]:
        raise ValueError(f"{config['name']} is coming soon.")
    return config


def for_project(project):
    return get(project.get("study_type", DEFAULT))


def onboarding():
    return [{"id": key, **{field: config[field] for field in ("name", "description", "available")}}
            for key, config in STUDY_TYPES.items()]


def project_flow(project):
    config = for_project(project)
    return {key: config[key] for key in ("name", "stages", "simulate", "design_available", "analyse_available", "question_fields")}
