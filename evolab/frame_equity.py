"""Conservative PROGRESS-Plus labels for factors named in saved source text."""

import re


# The labels follow Cochrane's PROGRESS-Plus framework. These patterns identify
# explicit mentions only. They do not establish representation or a disparity.
FACTORS = (
    ("Place of residence", r"place of residence|rural|urban|suburban|neighbou?rhoods?|remote communit(?:y|ies)"),
    ("Race, ethnicity, culture or language", r"race|racial|ethnicit(?:y|ies)|ethnic|ancestry|cultural background|language barriers?|primary language"),
    ("Occupation", r"occupations?|occupational|employment status|work settings?|shift workers?"),
    ("Gender or sex", r"gender|sex|female participants|male participants|women|men|transgender|non.binary"),
    ("Religion", r"religions?|religious affiliation|religious beliefs?"),
    ("Education", r"educational attainment|education levels?|years of education|schooling|literacy"),
    ("Socioeconomic status", r"socioeconomic|socio.economic|household incomes?|low.income|poverty|deprivation"),
    ("Social capital", r"social capital|social support|social networks?|community participation"),
    ("Plus factors such as age or disability",
     r"age|age groups?|ageing|aging|disabilit(?:y|ies)|disabled|sexual orientation|immigration status|caregiver support"),
)


def mentioned(quote):
    """Return factor labels named in a verbatim excerpt, in framework order."""
    return [label for label, pattern in FACTORS if re.search(r"\b(?:" + pattern + r")\b", quote, re.I)]
