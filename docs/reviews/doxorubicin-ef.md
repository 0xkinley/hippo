# Doxorubicin dose and ejection fraction

## Evaluation plan

The outcome is the difference in mean ejection fraction (EF) between mice receiving doxorubicin alone and their concurrent vehicle controls. EF is expressed in percentage points. Each dataset row identifies the publication, measurement location, elapsed day, and cumulative drug exposure at that visit. The dose history records only administrations through the visit. Time starts with the first administration.

For each dose, the fitted loss of EF builds as a saturating exponential. The contributions of earlier doses add. The model fits one nonnegative slope and one shared onset time to the training measurements, with equal total weight per paper. The candidate onset times were fixed at 1, 2, 4, 7, 14, 28, and 56 days. The estimate of absolute EF uses a reference learned entirely from the training controls. The model assumes transferable group responses across studies and persistent injury. It does not identify recovery kinetics, individual differences, or the effect of chronic stress.

Before fitting, we reserved the University of Antwerp study, DOI 10.1186/s40959-024-00241-1. Its two treated/control EF comparisons were assigned to a separate extractor. The fitting process receives the reserved schedule and visit days. The fitting process has no access to the reserved EF values. The prespecified primary score is mean absolute error in the treated-minus-control difference, averaged across the reserved visits. The comparator predicts zero drug effect at every visit. A secondary score evaluates error in absolute EF using the model's training reference.

The model specification digest before outcome disclosure was `286eadb8b0248228248da19f59dfa10ec8f68abf05af860e10841030134b6eef`. The frozen parameter and prediction file contains a digest of all training records. The live application reproduces this fit and checks the frozen predictions before scoring the reserved outcomes.

The original neuroscience references address how to compare modeled and empirical behavior. Romani et al. compared a simulated Schaffer collateral response in rat hippocampus with experimental recordings. Sasaki et al. measured CA1 neural responses in rat preparations. The virtual-rodent team tested movement imitation on held-out movements. Here, the empirical comparison concerns cardiac EF at held-out drug exposures and visits. [Romani et al., Fig. 4](https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3002861#pbio-3002861-g004) · [Sasaki et al.](https://pubmed.ncbi.nlm.nih.gov/16613875/) · [Virtual rodent](https://pmc.ncbi.nlm.nih.gov/articles/PMC12080270/)

## Frozen fit and test

Ten comparisons came from three training studies. They include acute and weekly schedules, both sexes, multiple strains and responses ranging from impaired EF to small increases. The one-day onset was the shortest candidate evaluated. The fitted slope was 0.225 EF points per mg/kg and the training control mean was 62.97%. The SHA-256 fingerprint of the fit and its two predictions was `c2c2cba6689ee1795e4fdb3ef7f106e66e9f198a5869a30555e584efc46ee6d7` before the reserved outcomes were opened. [Toldo et al., Table 1](https://pmc.ncbi.nlm.nih.gov/articles/PMC3597611/#pone-0058421-t001) · [Pecoraro et al., Table 1](https://www.mdpi.com/1422-0067/18/10/2121) · [Agostinucci et al., Table 1](https://www.mdpi.com/1424-8247/16/3/391)

| Day | Cumulative dose (mg/kg) | Measured saline EF | Measured drug EF | Measured difference (points) | Predicted difference (points) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 14 | 8 | ~69% | ~53% | −16 | −1.8 |
| 42 | 24 | ~72% | ~55% | −17 | −5.4 |

We read the mean bars in Figure 1B after freezing both predictions. The four means are rounded to whole percentages. In the publisher's 1750 × 2482 image, the 0% and 100% tick centers are approximately 1271 and 850 pixels from the top. The week-2 vehicle and drug bar tops fall near rows 982 and 1048, and the week-6 tops near rows 966 and 1041. The symbols overlaid on the bars limit reading precision. Each observed difference uses the corresponding visit's saline mean. [Krüger et al., Figure 1](https://link.springer.com/article/10.1186/s40959-024-00241-1/figures/1)

The fitted model underestimated the observed reduction at both visits. Mean absolute error in the drug effect was approximately **12.9 EF points**, compared with **16.5** for assuming no effect. Mean absolute error in absolute treated EF was **5.4 points**. The lower absolute error partly reflects that the model's control reference was already below the study's measured control EF. This one external study supplies two visits and does not establish accuracy across doses, strains, or laboratories.
