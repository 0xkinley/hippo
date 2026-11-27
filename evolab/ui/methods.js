"use strict";

// The guide describes published methods. Workflow entries below point to results the engine actually records.
const methodTopics = {
  all: "All research questions",
  prediction: "Evaluate a prediction model",
  groups: "Compare groups or paired measurements",
  survival: "Compare time until an event",
  sites: "Compare hospitals or datasets",
  agreement: "Compare measuring instruments",
  ecology: "Compare communities of species",
  multiple: "Account for many hypotheses"
};

const researchMethods = [
  {
    topic: "prediction", name: "AUROC", kind: "Performance measure",
    question: "Can a score rank people with disease above people without it?",
    data: "One held-out score and a confirmed yes-or-no outcome per person. Include people with both outcomes.",
    read: "An area under the receiver operating characteristic curve of 0.80 means about 80 of 100 disease/no-disease pairs are ordered correctly, counting ties as half. Chance is 0.50.",
    example: "The 4C Mortality Score team measured how well its model ranked hospital patients by outcome in a later group of admissions.",
    papers: [["Knight et al. · BMJ, 2020", "https://www.bmj.com/content/370/bmj.m3339"]],
    workflow: "Binary-outcome research studies and cross-hospital validation.",
    recorded: s => (s.kind === "research" && s.plan.metric === "auroc" && Number.isFinite(s.verification?.candidate)) ||
      (s.kind === "multisite" && s.verification?.sites?.length > 0)
  },
  {
    topic: "prediction", name: "Paired bootstrap interval", kind: "Uncertainty estimate",
    question: "How uncertain is the gain over the baseline?",
    data: "Keep the two models’ scores and the outcome together for each test patient. Resample patients. Repeated visits or clustered observations need a resampling unit that preserves their dependence.",
    read: "Recalculate the gain in each resample. A 95% interval spanning zero is compatible with either model leading. Resampling saved predictions describes uncertainty with the fits held fixed.",
    example: "Robin and colleagues described paired ROC resampling and illustrated model comparison with biomarkers measured in the same patients after a brain haemorrhage.",
    papers: [["Robin et al. · BMC Bioinformatics, 2011", "https://link.springer.com/article/10.1186/1471-2105-12-77"]],
    workflow: "Tabular model verification. The cross-hospital study resamples within each outcome class at each hospital.",
    recorded: s => (s.kind === "research" && Array.isArray(s.verification?.interval)) ||
      (s.kind === "multisite" && s.verification?.sites?.some(site => site.pool?.interval || site.repeat?.interval))
  },
  {
    topic: "prediction", name: "Paired DeLong test", kind: "Hypothesis test",
    question: "Do two fixed models differ in how well they rank the same patients?",
    data: "Two scores for every independent held-out patient, plus the binary outcome. Keep the patient pairing intact. Both classes need enough cases for the large-sample approximation.",
    read: "Report the difference in AUROC and its interval. The test asks how compatible the observed difference is with equal ranking performance.",
    example: "DeLong and colleagues derived a comparison that accounts for the correlation between ROC areas measured on the same people.",
    papers: [["DeLong, DeLong & Clarke-Pearson · Biometrics, 1988", "https://pubmed.ncbi.nlm.nih.gov/3203132/"]],
    workflow: "Compare two frozen models at each hospital using saved predictions, alongside the original paired bootstrap intervals.",
    recorded: s => s.kind === "multisite" && Boolean(s.delong?.sites.length),
    resultPage: "experiments/delong"
  },
  {
    topic: "prediction", name: "Calibration plot and slope", kind: "Probability check",
    question: "When a model predicts a 20% risk, does the event happen about one time in five?",
    data: "Held-out predicted probabilities and observed yes-or-no outcomes for the same time horizon. Raw ranking scores need a probability model fitted on development data first.",
    read: "Compare predicted risk with observed frequency across the risk range. A calibration slope near 1 and an intercept near 0 are desirable. A good overall average can hide errors at high risk.",
    example: "The 4C team checked calibration as well as AUROC. In its validation cohort the overall predicted and observed mortality were both about 30%.",
    papers: [["Knight et al. · BMJ, 2020", "https://www.bmj.com/content/370/bmj.m3339"]]
  },
  {
    topic: "groups", name: "Welch’s two-sample t-test", kind: "Hypothesis test",
    question: "Do two independent groups have different averages?",
    data: "A numeric measurement for each independent participant and a two-group label. The groups can have unequal variances. Small groups with extreme outliers need particular care.",
    read: "Report the difference in means in the original units and a confidence interval. The test evaluates equal population means.",
    example: "Delacre and colleagues simulated groups with varying sizes and variances to study how often common t-tests falsely detect a difference.",
    papers: [["Delacre, Lakens & Leys · International Review of Social Psychology, 2017", "https://doi.org/10.5334/irsp.82"]]
  },
  {
    topic: "groups", name: "Paired t-test", kind: "Hypothesis test",
    question: "How much did a measurement change within each matched pair?",
    data: "Two numeric readings per participant or explicitly matched pair, with a pairing ID. Pairs should be independent. With a small sample, the within-pair differences should be roughly normal.",
    read: "Compute the difference inside each pair, then report the mean difference and its confidence interval. The direction depends on which reading you subtract first.",
    example: "Mockford and Marshall compared noise levels at paired urban and rural bird recording sites. Their pairing was part of the field design.",
    papers: [["Mockford & Marshall · Proceedings of the Royal Society B, 2009", "https://pmc.ncbi.nlm.nih.gov/articles/PMC2817215/"]]
  },
  {
    topic: "groups", name: "Wilcoxon signed-rank test", kind: "Hypothesis test",
    question: "Do paired measurements tend to shift in one direction?",
    data: "Two measurements on the same person or matched unit. The differences must have meaningful magnitudes. For a location-shift interpretation, their distribution should be roughly symmetric.",
    read: "Rank the sizes of the nonzero differences and retain their signs. Report the observed paired changes in their original units alongside the test.",
    example: "In a crossover trial, Gupta and colleagues compared each participant’s blood pressure after high- and low-sodium diets using signed ranks.",
    papers: [["Gupta et al. · JAMA, 2023", "https://jamanetwork.com/journals/jama/fullarticle/2811931"]]
  },
  {
    topic: "groups", name: "Fisher’s exact test", kind: "Hypothesis test",
    question: "Did a yes-or-no event occur more often in one of two groups?",
    data: "Counts of events and non-events in each of two independent groups over a common follow-up period. It also works with small cell counts.",
    read: "The exact p-value tests association conditional on the table margins. Report the group event rates and their absolute difference so readers can judge the size of the effect.",
    example: "The 65 Trial compared 90-day mortality between two blood-pressure management strategies and reported the absolute risk difference with an interval.",
    papers: [["Lamontagne et al. · JAMA, 2020", "https://jamanetwork.com/journals/jama/fullarticle/2761427"]]
  },
  {
    topic: "groups", name: "One-way analysis of variance (ANOVA)", kind: "Hypothesis test",
    question: "Do average measurements differ across several groups?",
    data: "One numeric response and one categorical group per independent experimental unit. The classical F-test assumes comparable within-group variances and roughly normal residuals.",
    read: "The overall test asks whether all group means are equal. To identify particular differences, report prespecified contrasts or adjusted follow-up comparisons with intervals.",
    example: "Veiga and colleagues used plant species as the grouping factor when comparing root colonisation and growth responses across 12 species.",
    papers: [["Veiga et al. · PLOS ONE, 2011", "https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0027825"]]
  },
  {
    topic: "survival", name: "Kaplan–Meier curves and log-rank test", kind: "Time-to-event analysis",
    question: "Does the time until an event differ between groups?",
    data: "A common starting point, follow-up duration, event indicator and group for each person. For someone whose observation ended before the event, record the last known event-free time. Censoring should be independent of the event risk within groups.",
    read: "The curves estimate the share still event-free over time. The log-rank test compares the groups across observed event times. Show numbers at risk, especially late in follow-up. Crossing curves can make a single test hard to interpret.",
    example: "Alongside its fixed-day mortality comparison, the 65 Trial used a log-rank test for duration of survival after randomisation.",
    papers: [["Lamontagne et al. · JAMA, 2020", "https://jamanetwork.com/journals/jama/fullarticle/2761427"]]
  },
  {
    topic: "sites", name: "Within-site permutation test", kind: "Hypothesis test",
    question: "Could hospital membership alone explain the apparent ranking?",
    data: "A hospital label, held-out score and observed outcome for every patient. Under the null, scores must be exchangeable within each hospital. Families or repeated visits may require smaller blocks or a different design.",
    read: "Shuffle scores inside each hospital and compare observed AUROC with the shuffled scores’ AUROCs. A small p-value suggests predictive information survives within hospitals. Other confounding can still contribute.",
    example: "Winkler and colleagues used restricted permutations with Human Connectome Project data to respect dependence. hippo applies the blocking principle to hospitals.",
    papers: [["Winkler et al. · NeuroImage, 2015", "https://pubmed.ncbi.nlm.nih.gov/26074200/"]],
    workflow: "Pooled cross-hospital validation with one hospital held out per fit.",
    recorded: s => s.kind === "multisite" && Boolean(s.verification?.source_check)
  },
  {
    topic: "sites", name: "Random-effects meta-analysis and I²", kind: "Evidence synthesis",
    question: "Across hospitals, what is the average gain and how much does it vary?",
    data: "One comparable effect per independent site and an estimate of its sampling variance. Use the same outcome, metric and direction in each site.",
    read: "A random-effects model estimates an average allowing the underlying effects to vary. I² estimates the share of observed variation beyond sampling noise. A zero estimate from just a few sites leaves considerable uncertainty.",
    example: "Higgins and colleagues illustrated I² with clinical trials. Röver and colleagues examined uncertainty intervals when few studies are available. hippo uses the modified Knapp–Hartung interval for its combined local gains.",
    papers: [["Higgins et al. · BMJ, 2003", "https://pubmed.ncbi.nlm.nih.gov/12958120/"],
      ["Röver et al. · BMC Medical Research Methodology, 2015", "https://pubmed.ncbi.nlm.nih.gov/26573817/"]],
    workflow: "Cross-hospital validation in Repeat and combine mode.",
    recorded: s => s.kind === "multisite" && Number.isFinite(s.verification?.repeat?.i2)
  },
  {
    topic: "sites", name: "Friedman test", kind: "Hypothesis test",
    question: "Across independent datasets, do several algorithms consistently rank differently?",
    data: "A score for every algorithm on every dataset, measured under the same evaluation rules. Give each dataset one row. Multiple folds from one dataset are dependent.",
    read: "Rank the algorithms within each dataset and compare their ranks overall. Adjust pairwise follow-ups if you want to identify the algorithms that differ. Show the actual gains too.",
    example: "Demšar analysed comparisons of learning algorithms across multiple datasets and described a Friedman test followed by adjusted comparisons for three or more algorithms.",
    papers: [["Demšar · Journal of Machine Learning Research, 2006", "https://jmlr.org/papers/v7/demsar06a.html"]]
  },
  {
    topic: "agreement", name: "Bland–Altman limits of agreement", kind: "Measurement agreement",
    question: "Are two instruments close enough to use interchangeably?",
    data: "A reading from each instrument on each specimen or participant, in the same units. Decide what difference would be practically acceptable. Repeated readings per participant require an extension.",
    read: "Plot each pair’s difference against its average. The mean difference estimates bias. If differences have roughly constant spread and are approximately normal, the limits estimate where about 95% of individual differences lie.",
    example: "Bland and Altman used paired readings from two peak-flow meters to demonstrate why strongly correlated devices can still disagree by a practically important amount.",
    papers: [["Bland & Altman · The Lancet, 1986", "https://www-users.york.ac.uk/~mb55/meas/ba.htm"]]
  },
  {
    topic: "ecology", name: "Permutational multivariate analysis of variance (PERMANOVA)", kind: "Hypothesis test",
    question: "Do ecological communities differ in their overall species composition?",
    data: "A site-by-species table, sampling groups and a justified distance measure. Restrict permutations to match the sampling design and check within-group dispersion.",
    read: "Compare distances within and between groups against a permutation reference. Report the share of variation associated with the grouping. Unequal within-group spread can influence the result.",
    example: "Anderson developed this distance-based analysis for multivariate ecological experiments and illustrated it with community data.",
    papers: [["Anderson · Austral Ecology, 2001", "https://doi.org/10.1111/j.1442-9993.2001.01070.pp.x"]]
  },
  {
    topic: "multiple", name: "Benjamini–Hochberg correction", kind: "Multiple-testing adjustment",
    question: "When screening many hypotheses, how can we limit false discoveries?",
    data: "All valid p-values from a family of hypotheses defined before seeing results. The usual guarantee applies with independent tests or certain forms of positive dependence.",
    read: "At a chosen false discovery rate, the procedure controls the expected fraction of false positives among discoveries over repetitions. Report the family size, adjusted p-values and effect sizes.",
    example: "Benjamini and Hochberg evaluated the procedure in simulations and illustrated how to interpret multiple endpoints from one clinical trial.",
    papers: [["Benjamini & Hochberg · Journal of the Royal Statistical Society B, 1995", "https://doi.org/10.1111/j.2517-6161.1995.tb02031.x"]]
  }
];

function methodCard(method, studies) {
  const example = method.recorded && studies.find(s => s.status === "completed" && method.recorded(s));
  const references = method.papers.map(([title, url]) =>
    '<a href="' + escapeHTML(url) + '" target="_blank" rel="noopener noreferrer">' + escapeHTML(title) + uiIcon("arrow-up-right") + '</a>').join(' · ');
  return '<details class="method-card" data-topic="' + method.topic + '" data-supported="' + Boolean(method.workflow) + '">' +
    '<summary>' + uiIcon("chevron-right") + '<span><strong>' + escapeHTML(method.question) + '</strong><small>' + escapeHTML(method.name) + ' · ' +
    escapeHTML(method.kind) + '</small></span><span class="method-support' + (method.workflow ? ' supported">In hippo' : '">Guide only') +
    '</span></summary><div class="method-body"><dl><dt>Data you need</dt><dd>' + escapeHTML(method.data) +
    '</dd><dt>What the result tells you</dt><dd>' + escapeHTML(method.read) +
    '</dd><dt>What the researchers did</dt><dd>' + escapeHTML(method.example) + ' ' + references + '</dd>' +
    (method.workflow ? '<dt>Where hippo uses it</dt><dd>' + escapeHTML(method.workflow) +
      (example ? ' <a href="/?project=' + encodeURIComponent(example.id) + '#' + (method.resultPage || 'overview') + '">Open study results' + uiIcon("arrow-up-right") + '</a>' : '') + '</dd>' : '') +
    '</dl></div></details>';
}

function renderMethods(topic, availability) {
  if (!Object.hasOwn(methodTopics, topic)) topic = "all";
  const supportedOnly = availability === "available";
  if (!content.querySelector(".methods-guide")) {
    const studies = project ? [project, ...projects.filter(s => s.id !== project.id)] : projects;
    content.innerHTML = '<section class="methods-guide"><header class="intro"><h1>Methods guide</h1>' +
      '<p>Choose the question your data can answer. Each entry explains the design, the result and how a published study used the method.</p></header>' +
      '<details class="method-help"><summary>How do I choose a test?</summary>' +
      '<p>Start with what you measured and who you measured. Two readings from each person call for a paired analysis. Different people in each group call for an independent-group analysis. Fix the main question and method before checking the results.</p>' +
      '<p>A p-value tells you how often a result at least this extreme would occur if the test’s null hypothesis and other assumptions held. An effect estimate gives the size and direction. A confidence interval describes its uncertainty. A score such as AUROC measures predictive performance.</p></details>' +
      '<div class="method-filters"><label>Research question<select id="method-topic">' +
      Object.entries(methodTopics).map(([id, name]) => '<option value="' + id + '">' + name + '</option>').join('') +
      '</select></label><label class="checkbox"><input type="checkbox" id="methods-supported"> Only methods hippo already computes</label></div>' +
      '<p id="method-count" role="status"></p><div class="method-list">' + researchMethods.map(m => methodCard(m, studies)).join('') +
      '</div></section>';
  }
  content.querySelector("#method-topic").value = topic;
  content.querySelector("#methods-supported").checked = supportedOnly;
  let count = 0;
  for (const card of content.querySelectorAll(".method-card")) {
    card.hidden = (topic !== "all" && card.dataset.topic !== topic) || (supportedOnly && card.dataset.supported !== "true");
    if (!card.hidden) count++;
  }
  content.querySelector("#method-count").textContent = count ? count + (count === 1 ? " method" : " methods") :
    "This question currently has guide-only methods. Clear the availability filter to see the papers.";
}

document.addEventListener("change", event => {
  if (!["method-topic", "methods-supported"].includes(event.target.id)) return;
  location.hash = "methods/" + content.querySelector("#method-topic").value +
    (content.querySelector("#methods-supported").checked ? "/available" : "");
});
