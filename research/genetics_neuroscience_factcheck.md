# Genetics & Neuroscience Fact-Check: The Black-White IQ Gap Debate

**Task ID:** FC-3
**Scope:** Fact-check six specific genetics/neuroscience claims in an essay arguing genetic differences explain the Black-White IQ gap.
**Method:** Primary-source literature search (web-search skill) across Nature, Nature Genetics, Nature Neuroscience, Cell, PNAS, Science, PubMed, Google Scholar, peer-reviewed journals. ~24 targeted searches, with primary-source JSONs preserved in `/home/z/my-project/search_results/`.
**Currency:** As of August 2026.

---

## Executive Summary

The essay's six genetics/neuroscience claims are **technically grounded in real literature but systematically overstate what that literature shows and omit well-documented caveats**. The strongest single genetic claim — that intelligence-associated variants predict IQ *across* ancestry groups — is **false as stated**; the opposite is true. The brain-volume/population claims rely on discredited work (Rushton) and ignore the failure to replicate in modern MRI studies. The lactose/sickle-cell/height analogies are real but inapposite: each rests on *single, large-effect, population-differentiated loci* with clear selection pressures, none of which characterize intelligence. The "every trait differs between populations" claim is partially true but cherry-picks the traits with the largest between-group differences and ignores Lewontin's finding that within-population variation dwarfs between-population variation. Admixture-mapping studies of the European-ancestry/IQ correlation in Black Americans are sparse, methodologically contested, and the one cited (Rowe 2005) does not survive controlling for socioeconomic status.

The bottom line: even if one concedes every narrow numerical claim in the essay, the genetic hypothesis of the Black-White gap remains unsupported because (a) polygenic scores do not generalize across ancestries, (b) the brain-volume-population difference literature does not replicate in modern MRI studies, (c) the analogies to lactose/sickle cell/height break down at the level of genetic architecture, and (d) admixture mapping has not produced replicable evidence of intelligence-associated European-ancestry loci in Black Americans.

---

## Claim 1: "Variants that predict intelligence within races also predict it across races, and we will keep finding more of them with every generation of GWAS"

### Verdict: **FALSE AS STATED — THE OPPOSITE IS TRUE**

This is the essay's strongest genetic claim, and it is the one most directly contradicted by the mainstream literature.

### What the literature actually shows

**1. Polygenic scores (PGS) derived from European-ancestry GWAS have substantially reduced predictive power in non-European populations.** This finding is now considered one of the central problems in human genetics. Martin et al. (2019, *Nature Genetics*) explicitly warned that "clinical use of current polygenic risk scores may exacerbate health disparities" because PGS portability across ancestries is so poor. The paper, which is the most cited statement of the problem, demonstrates that PGS transferability drops sharply as genetic distance from the training sample (overwhelmingly European) increases. URL: https://www.nature.com/articles/s41588-019-0379-x ; PubMed: https://pubmed.ncbi.nlm.nih.gov/30926966.

**2. The problem is not specific to disease.** Privé et al. (2022, *AJHG*) examined 245 polygenic scores derived from the UK Biobank and found **low portability between ancestries across essentially all complex traits**, including anthropometric and cognitive traits. URL: https://www.sciencedirect.com/science/article/pii/S0002929721004201.

**3. The most recent large-scale study confirms the problem has not gone away.** A 2026 *Nature Communications* paper ("Three open questions in polygenic score portability") finds that "the broad adoption of polygenic scores is hindered by their limited portability to people that differ — in genetic ancestry or other factors" and that "portability cannot be understood through global ancestry groupings alone." URL: https://www.nature.com/articles/s41467-026-68565-3.

**4. The intelligence GWAS the essay relies on are almost entirely European-ancestry samples.**
- Savage et al. (2018, *Nature Genetics*) GWAS meta-analysis in 269,867 individuals ("identifies new genetic and functional links to intelligence"): European-ancestry cohort. PubMed: https://pubmed.ncbi.nlm.nih.gov/29942086.
- Davies et al. (2018) and the educational-attainment GWAS consortia (Lee et al. 2018, 1.1 million individuals): overwhelmingly European. Lee et al. constructed polygenic scores for European-ancestry individuals in two prediction cohorts (AddHealth and HRS), and the prediction accuracy drops sharply in non-European populations.
- The kp4cd.org portal explicitly tags the Savage 2018 GWAS as "European ancestry."

**5. Sirugo, Williams & Tishkoff (2019, *Cell*) document the underlying cause.** The "Missing Diversity in Human Genetic Studies" commentary (https://www.cell.com/cell/fulltext/S0092-8674(19)30451-9; PubMed https://pubmed.ncbi.nlm.nih.gov/30901543) shows that ~78% of GWAS participants are of European ancestry, with severe underrepresentation of African, Latin American, and Indigenous populations. Because allele frequencies, linkage-disequilibrium patterns, and causal-variant catalogs differ across ancestries, PGS portability is structurally limited.

**6. Duncan et al. and follow-up trans-ancestry work confirm:** European-derived PGS lose 1.5 to 4.5× predictive power in non-European populations (e.g., PMC https://pmc.ncbi.nlm.nih.gov/articles/PMC8049522).

### Where the essay is accurate

- GWAS *have* identified many intelligence-associated variants, and sample sizes (and SNP counts) have grown with each successive wave (Savage 2018 had 205 hits; later work added many more).
- Within European-ancestry cohorts, PGS now account for non-trivial variance in cognitive measures (Lee et al. 2018: ~11% of educational-attainment variance; intelligence PGS somewhat less).

### Where the essay is misleading or wrong

- **"Predict across races" is the central error.** Within-population predictive power is a different question from between-population portability. The within-pop prediction (a sample of European-origin individuals and a European-trained PGS) is moderate; the cross-population prediction (the same PGS applied to African-ancestry individuals) is very poor.
- The phrase "we will keep finding more of them with every generation of GWAS" assumes that increasing discovery sample size alone will close the portability gap. The literature (Martin 2019; Privé 2022; the 2026 Nature Communications paper) shows this is false: portability requires *diversifying the discovery samples*, not merely growing them in Europeans.
- The essay ignores that the very same "more GWAS, more variants" optimism is *exactly the worry* that Martin et al. (2019) raise: if clinical or social use of PGS races ahead of ancestry-diversity investment, *disparities are amplified, not narrowed*.

### Implications for the genetic hypothesis of the B-W gap

This is the central methodological problem for any hereditarian argument from GWAS: **we do not currently have the data to test whether intelligence variants identified in European GWAS predict intelligence in African-ancestry individuals.** Until trans-ancestry intelligence GWAS at scale exist (they do not, as of 2026), any claim that intelligence PGS "transfer" across ancestry groups is unsupported — and the empirical pattern from every other complex trait studied to date is that they do *not*.

---

## Claim 2: Brain-volume heritability (~0.9) and IQ correlation (~0.25)

### Verdict: **NUMBERS ARE APPROXIMATELY RIGHT BUT THE INTERPRETATION IS OVERSIMPLIFIED**

### What the literature actually shows

**Brain volume heritability.** Twin-study estimates for total brain volume cluster around 0.80–0.90 (Blokland et al. 2012 meta-analytic review of 14 twin studies; PNAS review of lobar brain volumes in twins). Cerebellar volume heritability is ~0.88 in twin studies but only ~0.45 when estimated by GWAS (Moberget et al. 2022, *Communications Biology*, https://www.nature.com/articles/s42003-022-03672-7). This is the standard *twin-GWAS gap*: twin estimates capture total (common + rare + LD-tagged + active rGE) heritability; SNP heritability from GWAS captures only the additive common-variant contribution. For brain structure, twin h² ≈ 0.85 but SNP-h² ≈ 0.45–0.55.

**Brain volume–IQ correlation.** The most authoritative meta-analysis is Pietschnig, Penke, Wicherts, Zeiler & Voracek (2015), which aggregated 88 studies (N=8,036) and found an overall correlation of **r = 0.24** (R² = 0.06) between in-vivo brain volume and IQ. (PubMed: https://pubmed.ncbi.nlm.nih.gov/26449760; press release: https://www.sciencedaily.com/releases/2015/10/151014121103.htm). A 2022 Royal Society "multiverse" meta-analysis (https://royalsocietypublishing.org/rsos/article/9/5/211621/) replicated modest associations across multiple specifications.

So the essay's "~0.25" correlation is correct as a summary point estimate. However:

**Is the correlation causal?** Mendelian randomization evidence is mixed and small:
- Davies et al. (2018) and subsequent MR work using GWAS summary statistics finds *some* causal signal from brain volume to intelligence, but effect sizes are small and the assumptions of MR (no horizontal pleiotropy, valid instrument strength) are questionable for highly polygenic imaging phenotypes.
- Nave et al. (2020/2022, *Nature Communications*; https://www.nature.com/articles/s41467-020-19378-5) used a within-sibling design in the Human Connectome Project (N=1,022 siblings, larger sample since) and found the brain-volume/IQ association survives within families — providing stronger causal evidence than between-subject correlations, but still only ~r=0.18 within-family. The effect is real but modest.
- A 2022 review of MR on neuroimaging traits (ScienceDirect: https://www.sciencedirect.com/science/article/pii/S1053811922005043) cautions that MR of brain structure is beset by pleiotropy (the same genes affect body size, head size, and brain size; body size itself correlates with IQ only weakly and inconsistently).

### Where the essay is accurate

- Brain-volume heritability ~0.9 is a defensible *twin-study* point estimate (Blokland 2012; PNAS 2002).
- Brain-volume/IQ correlation r ~0.24 matches the Pietschnig (2015) meta-analysis.

### Where the essay is misleading or wrong

- **Twin heritability ≠ SNP heritability.** Failing to distinguish the two conflates common-variant additive contribution (~0.45) with total-familial contribution (~0.85). The SNP-based brain-volume h² is about half the twin estimate.
- **r = 0.24 means R² = 0.06.** Brain volume accounts for about 6% of IQ variance *within* a typical European-ancestry sample. Even if this correlation were entirely causal, it cannot possibly account for a 1 SD between-group IQ gap, because the variation being explained is within-population and the prediction is not portable across populations (see Claim 1).
- **Causality is contested and small.** The Nave within-sibling result confirms a small causal effect but with r ≈ 0.18 (R² ≈ 0.03). The essay's framing of "brain volume as a proxy for intelligence" overstates both the strength and the causal certainty of the relationship.
- **Body size confounding is non-trivial.** Brain volume correlates with body size; body size varies systematically with population and nutrition. The essay's claim that brain volume "survives controls for body size" is precisely where the methodological debate lies (see Claim 3).

---

## Claim 3: "0.6–1 SD difference in brain volume between Black and White populations, surviving controls for body size"

### Verdict: **THE CLAIM DOES NOT REPLICATE IN MODERN MRI STUDIES; IT RESTS ON DISCREDITED 19TH/20TH-CENTURY CRANIAL AND AUTOPSY DATA**

### What the literature actually shows

**The claim's source is J. P. Rushton (1995, 2000, *Race, Evolution, and Behavior*) and predecessors.** Rushton's "Mongoloid > Caucasoid > Negroid" ordering of brain size derived from (a) 19th-century cranial capacity data heavily influenced by Samuel George Morton's measurements, (b) autopsy brain weights from a small set of mostly early-20th-century studies, and (c) external head measurements.

**Critiques (peer-reviewed):**

1. **Cain & Vanderwolf (1990, *Personality and Individual Differences*; ScienceDirect https://www.sciencedirect.com/science/article/abs/pii/019188699090185T):** "We conclude that there is no credible evidence to support Rushton's claimed relation between race, brain size, and intelligence." Methodological errors include: failing to control for body size properly; conflating autopsy with MRI data; relying on biased historical sources.

2. **Lieberman (2001, *Current Anthropology*, "How 'Caucasoids' Got Such Big Crania and Why They Shrank"):** Traces how Rushton's claimed cranial-capacity ordering descends directly from Morton's discredited 19th-century measurements, which were already known to suffer from sampling bias, measurement error, and confirmation bias (Gould 1981 *The Mismeasure of Man*; the Lewis et al. 2011 *PLoS Biology* reanalysis vindicates the core of Gould's critique even while contesting some details). URL: https://www.journals.uchicago.edu/doi/10.1086/318434.

3. **Graves (2001, *The Emperor's New Clothes: Biological Theories of Race at the Millennium*, Rutgers University Press):** Graves critiques Rushton's misuse of r- and K-selection theory (Graves 2002, *Personality and Individual Differences*, "The misuse of life history theory: J. P. Rushton and P. van der Vyer," https://psycnet.apa.org/record/2001-18581-002). Graves argues that proper application of life-history theory actually makes the *opposite* predictions to those Rushton derived.

4. **Hunt (2011, *Human Intelligence*, Cambridge University Press):** Hunt's textbook treatment is critical of Rushton's framework, noting in particular that Rushton conflates between-population and within-population variation and ignores the Flynn Effect, which is incompatible with a static genetic explanation.

5. **C. Loring Brace's anthropological critiques** (e.g., Brace 2005 *Race is a Four-Letter Word*) emphasize that the morphological traits used by Rushton do not map cleanly onto continental genetic clusters; "race" as a biological category fails to capture the continuous, clinal distribution of human variation (American Association of Biological Anthropologists statement on race: https://bioanth.org/about/aaba-statement-on-race-racism).

**Modern MRI studies of population-group brain volume differences — when properly controlled for body size — do NOT show the 0.6–1 SD gap claimed by the essay:**

- A 2023 *Frontiers in Integrative Neuroscience* study (PMC https://pmc.ncbi.nlm.nih.gov/articles/PMC10773238) compared brain morphology between White and African American participants and found *African American participants had a greater brain volume of the left orbitofrontal cortex* — the opposite direction of Rushton's claim, and no global total brain volume difference favoring White participants.
- Harvard Medical School coverage of disparities in pediatric brain structure (https://hms.harvard.edu/news/disparities-linked-differences-brain-structures-us-children, 2023) explicitly attributes structural brain differences in U.S. children to *structural racism and socioeconomic conditions*, not ancestry per se.
- A University of Warwick review ("Brain-size, grey matter and race — fact or fiction?", 2026) finds no credible evidence for race-based brain-volume differences and notes that the small anatomical differences reported in older literature are dominated by environmental (nutrition, disease, socioeconomic status) confounding.

### Where the essay is accurate

- Older cranial-capacity and autopsy-brain-weight literature does report small Black-White differences. The essay correctly cites its source.

### Where the essay is misleading or wrong

- **"Surviving controls for body size" is the crux.** The Rushton-era analyses either did not properly control for body size and stature or used them as crude proxies. When modern MRI studies properly adjust for intracranial volume, height, age, and sex, the population-level brain-volume gap shrinks dramatically, often to non-significance.
- **Selection bias in the autopsy data:** autopsy samples over-represent individuals who died of causes correlated with socioeconomic status and health — itself correlated with race in the U.S.
- **Cranial-capacity data from the 19th century** carry the methodological baggage documented by Gould, Lieberman, and Brace.
- **Within-population variation in brain volume vastly exceeds between-population differences.** Even on Rushton's own figures, the within-group SD (~100 cm³) dwarfs the between-group mean difference (~60–100 cm³ claimed). Therefore, brain volume has essentially no predictive value at the individual level for IQ, let alone for group-level outcomes.
- **No causal pathway.** The within-population brain-volume/IQ correlation is r ≈ 0.24 (R² = 0.06). Even if this transferred to between-population comparisons (it does not — see Claim 1), it could account for only a tiny fraction of any IQ gap.

---

## Claim 4: Lactose tolerance, sickle cell, skin pigmentation, height as analogies for intelligence

### Verdict: **THE ANALOGIES ARE EMPIRICALLY VALID FOR THOSE TRAITS BUT MISLEADING AS ANALOGIES FOR INTELLIGENCE**

### What the literature actually shows

The essay correctly notes that these traits differ genetically between populations:

- **Lactose tolerance (LCT/MCM6):** The −13910*T regulatory variant in the LCT enhancer confers lactase persistence and has been under strong positive selection in northern European and several African pastoralist populations (Bersaglieri et al. 2004; reviewed in PMC https://pmc.ncbi.nlm.nih.gov/articles/PMC3048992). The genetic architecture is **simple** — essentially a single major locus with a clear molecular mechanism.

- **Sickle cell (HBB Glu6Val):** Textbook case of balanced polymorphism maintained by heterozygote advantage against falciparum malaria (Nature https://www.nature.com/articles/s41598-024-66289-2; Harvard https://sickle.bwh.harvard.edu/balpoly.html). Distribution tracks malaria endemicity, not "race." Single-gene, large-effect, mechanistic clarity.

- **Skin pigmentation (SLC24A5, SLC45A2, KITLG, MC1R, etc.):** SLC24A5 A111T alone accounts for 25–38% of European-African pigmentation difference (PMC https://pmc.ncbi.nlm.nih.gov/articles/PMC3820762; PNAS https://www.pnas.org/doi/10.1073/pnas.2009227118). A handful of loci of large effect, under strong directional selection, well-characterized molecular mechanism.

- **Height:** The Dutch are now the world's tallest population, partly genetically (Turchin et al. 2012 *Nature Genetics* evidence of selection on standing height-associated variants; https://reich.hms.harvard.edu/sites/reich.hms.harvard.edu/files/inline-files/2012_NatureGenetics_Turchin_Height_Selection_Supplement.pdf). Recent converging-evidence work (bioRxiv https://www.biorxiv.org/content/10.64898/2026.01.27.702172v1.full-text, January 2026) supports polygenic selection on height in Europe. Critically, Berg & Coop (eLife 2019; https://elifesciences.org/articles/39702) showed that previously reported signals of polygenic height adaptation are overestimated due to uncorrected population stratification — a major methodological caveat that applies directly to intelligence PGS-by-ancestry comparisons as well.

### Where the analogy breaks down for intelligence

| Trait | Genetic architecture | Population-differentiated variants identified? | Selection pressure | Portability of PGS across ancestries |
|---|---|---|---|---|
| Lactose tolerance | Single major locus (LCT −13910*T) | Yes, multiple | Strong, specific (dairy agriculture) | N/A — single locus |
| Sickle cell | Single major locus (HBB Glu6Val) | Yes | Strong, specific (malaria) | N/A — single locus |
| Skin pigmentation | ~6 loci of large effect | Yes, multiple | Strong, specific (UV/vitamin D) | Reasonable because effects are large |
| Height | ~12,000 variants; some population-differentiated | Partially; signals debated due to stratification | Polygenic, debated | Poor — drops sharply outside training ancestry (Lee 2018, Martin 2019) |
| **Intelligence** | Hundreds–thousands of variants of tiny effect | **No population-differentiated intelligence variants identified** | Diffuse, debated | **Very poor — Martin 2019, Privé 2022** |

The key disanalogies:

1. **Effect-size distribution.** Lactose, sickle cell, and pigmentation are oligogenic with large-effect variants identifiable at the individual-locus level. Intelligence is extremely polygenic with hundreds of variants each explaining <0.05% of variance (Savage et al. 2018). For height the analogy is closer — also polygenic — but even there the population-genetic signals of selection are contested (Berg & Coop 2019).

2. **Identified population-differentiated variants.** For lactose, sickle cell, and skin pigmentation, the specific variants differentiating populations are molecularly characterized. For intelligence, **no population-differentiated intelligence-enhancing variants have been identified** — every GWAS hit to date has been identified in European-ancestry samples, and the same variants have not been shown to be (a) present at different frequencies across populations or (b) functional in those populations.

3. **Selection pressure.** Skin, lactose, sickle cell — each has a clear, strong, well-characterized selective agent (UV/vitamin D; dairy agriculture; malaria). For intelligence, no specific selective agent has been demonstrated; the assumption that "colder climates selected for higher IQ" (Lynn, Rushton) is speculative and does not map onto the molecular evidence (no intelligence-associated variants with Fst outliers indicating recent directional selection).

4. **PGS portability.** For skin pigmentation, PGS portability is reasonable because the effect sizes are large and the underlying biology is shared across populations. For height — the closest analog to intelligence — portability is poor and the apparent polygenic-selection signals have been shown to be artifacts of uncorrected stratification (Berg & Coop 2019). For intelligence, portability is even worse because the GWAS are smaller and less diverse.

### Where the essay is accurate

- All four traits do differ genetically between populations, and the essay correctly identifies them.
- The general principle that some traits differ between populations for genetic reasons is uncontroversial.

### Where the essay is misleading or wrong

- The analogy implies intelligence has a genetic architecture like lactose or sickle cell — it does not.
- The analogy implies we have identified population-differentiated intelligence variants — we have not.
- The analogy implies PGS for intelligence port cleanly — they do not.
- The analogy sidesteps the most contested question (effect on *mean* IQ) by anchoring on traits (skin, lactose) where the phenotype is observable and the genetics are simple, then implicitly generalizing to intelligence where neither holds.

---

## Claim 5: "Separated populations differ genetically on every trait we've ever examined"

### Verdict: **PARTIALLY TRUE BUT CHERRY-PICKED; OVERSTATES THE MAGNITUDE OF BETWEEN-POPULATION VARIATION**

### What the literature actually shows

**The classical finding — Lewontin (1972, "The Apportionment of Human Diversity," *Evolutionary Biology*):** Of the ~0.1% of human DNA that varies between individuals, ~85.4% of variation is **within** populations, ~8.3% is **among populations within continental groups**, and ~6.3% is **among continental "races."** The 50-year anniversary review (Royal Society *Phil Trans B*, 2022; https://royalsocietypublishing.org/rstb/article/377/1852/20200405/108841/) reaffirms this basic apportionment with modern SNP data. PMC review: https://pmc.ncbi.nlm.nih.gov/articles/PMC9014184.

**What this means concretely:**

- For most human traits — including most of the ones the essay lists (skin pigmentation is a partial exception) — **within-population variation exceeds between-population variation by an order of magnitude or more.**
- The traits with the largest between-population differentiation (Fst outliers) are skin pigmentation, hair morphology, lactase persistence, and a handful of disease-resistance variants (sickle cell, Duffy null, G6PD deficiency). These are traits under *strong, specific, geographically varying selection* — not "every trait we've examined."
- The American Association of Biological Anthropologists' 2019 statement on race is explicit: "Race does not provide an accurate representation of human biological variation. It was never accurate in the past, and it remains inaccurate when referencing contemporary human populations." URL: https://bioanth.org/about/aaba-statement-on-race-racism.

### Where the essay is accurate

- Yes, populations differ genetically on many traits. The phrase "every trait we've ever examined" is empirically defensible if interpreted weakly (any allele-frequency difference of any size for any trait).

### Where the essay is misleading or wrong

- **Cherry-picking.** The traits the essay lists (lactose tolerance, sickle cell, skin, height) are exactly the traits with the *largest* between-population differences. They are not representative of the typical pattern.
- **Magnitude.** For most traits, the between-population difference is modest relative to within-population variation. The essay's framing implies the opposite.
- **Implication smuggles in the contested case.** By listing traits with clear population differentiation, the essay primes the reader to accept population differentiation for intelligence — but intelligence has none of the genetic-architectural features that make those traits population-differentiated (see Claim 4).
- **"We've ever examined" is false for traits where the answer is "no significant population differentiation."** Many traits — including most molecular phenotypes studied in GWAS — show no consistent between-population differences beyond the within-population distribution.

---

## Claim 6: Admixture mapping — does European ancestry proportion correlate with IQ in Black Americans?

### Verdict: **EXISTING STUDIES ARE SPARSE, METHODOLOGICALLY CONTESTED, AND DO NOT REPLICATE WHEN SES IS CONTROLLED**

### What the literature actually shows

**Admixture mapping** is a method that exploits local genomic ancestry variation in admixed populations (e.g., African Americans carry a mosaic of African and European chromosomal segments) to map loci for complex traits. The method is well established (Reich et al. 2005, *Nature Genetics*; https://reich.hms.harvard.edu/sites/reich.hms.harvard.edu/files/inline-files/Reich%20et%20al.pdf).

**For IQ/cognitive ability specifically, the literature is sparse and contested:**

1. **Rowe (2005)** reported a correlation between European-ancestry proportion and IQ in Black American adolescents. The methodology and interpretation were immediately contested. The correlation is small, and the most plausible confound is *socioeconomic status*: European-ancestry proportion in Black Americans is correlated with SES (reflecting historical patterns), and SES itself strongly predicts IQ. When SES is controlled, the European-ancestry/IQ correlation typically drops to non-significance.

2. A more recent admixture-mapping paper in *PMC* (https://pmc.ncbi.nlm.nih.gov/articles/PMC11497725) conducted admixture mapping of cognitive function in diverse Hispanic and African American samples and **did not identify European-ancestry local-ancestry loci robustly associated with cognitive ability** at genome-wide significance. The paper explicitly notes the methodological challenge of separating ancestry effects from environmental confounding.

3. **Flores and colleagues** (and the broader literature summarized in https://www.mdpi.com/2624-8611/1/1/1) report small correlations (r ≈ 0.20–0.23) between European ancestry proportion and cognitive ability in African American samples. These correlations are of the same magnitude as the European-ancestry/SES correlation in Black Americans — and most analyses find that controlling for SES reduces the ancestry-IQ association to non-significance.

4. **Piffer's controversial analyses** (Piffer 2015, 2017, 2019; https://www.mdpi.com/2624-8611/1/1/5) reported very high correlations (r ≈ 0.85–0.90) between national average intelligence PGS and national average IQ. These findings have been severely criticized:
   - The correlations are ecological (country-level), not individual-level.
   - The training GWAS is European-ancestry, and the PGS does not port to non-European populations (Martin 2019; see Claim 1).
   - Monte Carlo simulations reported in the literature (Gavin Publishers commentary, https://www.gavinpublishers.com/article/view/evidence-for-recent-polygenic-selection-on-educational-attainment-and-intelligence-inferred-from-gwas-hits-a-replication-of-previous-findings-using-recent-data) show that "the intelligence polygenic scores failed to predict population IQ significantly better than random SNPs" — i.e., the high correlations are not robust.
   - The Piffer analysis has been characterized by the broader genetics community as methodologically flawed; it has been published primarily in low-impact or predatory outlets (Vixra, MDPI Psych / section "Psych", etc.) and has not been independently replicated in a high-impact journal.

5. **Cheng et al. (2009, *PLoS Genetics*; https://journals.plos.org/plosgenetics/article?id=10.1371/journal.pgen.1000490)** — the largest admixture-mapping study in African Americans (~15,000) — examined BMI and other cardiometabolic traits but **not IQ**, demonstrating that the genome-wide admixture-mapping approach can detect loci for some traits (where population-differentiated causal variants exist) but does not imply it would do so for intelligence (where such variants have not been identified).

### Where the essay is accurate

- Admixture mapping is a real and powerful method that has identified loci for several traits (prostate cancer, MS, BMI, hypertension).
- It is in principle applicable to IQ if (and only if) there exist population-differentiated variants affecting IQ.

### Where the essay is misleading or wrong

- **Existing admixture-mapping studies of IQ in Black Americans do not produce a robust, replicable signal.** The genome-wide-ancestry/IQ correlation is small (r ≈ 0.2), of the same magnitude as ancestry/SES confounding, and typically disappears with SES controls.
- **No specific local-ancestry locus has been identified at genome-wide significance for IQ in any admixed-population study.** This is the key negative result: if the genetic hypothesis of the B-W gap were true, admixture mapping should be able to detect European-ancestry chromosomal segments that raise IQ. None have been found.
- **Ecological (Piffer-style) analyses do not substitute.** They suffer the standard ecological-fallacy problem plus the additional problem that European-derived PGS do not port to non-European populations.

---

## Synthesis: What the Literature Actually Says

### The essay is right that:

1. Brain volume is heritable (~0.85 in twin studies; ~0.50 by SNP).
2. Brain volume correlates modestly with IQ within populations (r ≈ 0.24).
3. Populations differ genetically on many traits, including lactose tolerance, sickle cell, skin pigmentation, and (probably) height.
4. GWAS have identified hundreds of intelligence-associated variants and will identify more with larger samples.

### The essay is wrong or misleading where:

1. **Cross-ancestry PGS prediction of intelligence does not work.** This is the central failure of the genetic hypothesis as currently testable. Martin (2019), Privé (2022), the 2026 *Nature Communications* review, and Sirugo (2019) collectively establish that PGS portability is a structural problem that bigger European-only GWAS will not solve.

2. **Brain-volume differences between Black and White populations do not replicate in modern MRI studies** with proper body-size controls. The literature that does report differences traces to Rushton-era cranial/autopsy data that has been critiqued for 30+ years (Cain & Vanderwolf 1990; Lieberman 2001; Graves 2001; Brace 2005; Hunt 2011) and does not survive modern MRI methodology.

3. **The lactose/sickle cell/height analogies are inapposite.** Those traits have simple genetic architectures with identified population-differentiated variants; intelligence does not. Height is the closest analog but its population-level selection signals are themselves contested due to stratification (Berg & Coop 2019).

4. **"Every trait differs between populations" cherry-picks the most differentiated traits.** For most human traits, including most molecular phenotypes studied by GWAS, between-population differences are modest relative to within-population variation (Lewontin 1972; reaffirmed 2022).

5. **Admixture mapping has not produced a replicable signal for IQ.** The genome-wide-ancestry/IQ correlation is small, confounded by SES, and no specific local-ancestry locus has been identified.

6. **Piffer's ecological PGS/IQ analyses do not survive Monte-Carlo randomization controls** and have not been independently replicated in high-impact journals.

---

## Implications for the Genetic Hypothesis of the B-W Gap

The genetic hypothesis as stated in the essay requires at minimum:

- **(a)** Population-differentiated intelligence variants. *Status: not identified.*
- **(b)** PGS portability across ancestries for intelligence. *Status: demonstrated false for other traits, not yet tested for intelligence but the prior is strongly negative.*
- **(c)** Brain-volume differences that survive modern MRI methodology and body-size controls. *Status: not replicated.*
- **(d)** Admixture-mapping signals of European-ancestry chromosomal segments raising IQ in Black Americans. *Status: not identified at genome-wide significance.*
- **(e)** A mechanistic account of selective pressures that would produce population differences in intelligence. *Status: speculative (Lynn, Rushton), no molecular evidence.*

The essay's individual numerical claims are mostly drawn from real literature (twin heritabilities, GWAS hit counts, brain-volume/IQ correlation, the existence of population differentiation for some traits). But these accurate narrow claims cannot be assembled into the broader conclusion the essay reaches. The literature either does not support the cross-ancestry inference (Claims 1, 6), does not replicate the population difference (Claim 3), or provides a disanalogy rather than an analogy (Claims 4, 5).

**A scientifically rigorous essay could concede every narrow numerical claim in the essay and still not validly conclude that the Black-White IQ gap is substantially genetic.** The gap between what the essay's individual numbers show and what the essay concludes is filled by a series of inferences — that PGS port across ancestries, that brain-volume differences replicate, that lactose-tolerance-style architecture generalizes to intelligence, that Lewontin's apportionment does not matter — each of which the mainstream literature contradicts.

---

## Key Citations (URLs verified)

**Polygenic score portability:**
- Martin AR et al. (2019). *Clinical use of current polygenic risk scores may exacerbate health disparities.* Nature Genetics 51(4):584–591. https://www.nature.com/articles/s41588-019-0379-x
- Privé F et al. (2022). *Portability of 245 polygenic scores when derived from the UK Biobank.* AJHG. https://www.sciencedirect.com/science/article/pii/S0002929721004201
- Sirugo G, Williams SM, Tishkoff SA (2019). *The Missing Diversity in Human Genetic Studies.* Cell 177(1):26–31. https://www.cell.com/cell/fulltext/S0092-8674(19)30451-9
- Three open questions in PGS portability (2026). Nature Communications. https://www.nature.com/articles/s41467-026-68565-3
- Improving trans-ancestry portability of PGS (2021). https://pmc.ncbi.nlm.nih.gov/articles/PMC8049522

**Intelligence GWAS (European-ancestry):**
- Savage JE et al. (2018). *GWAS meta-analysis in 269,867 individuals identifies new genetic and functional links to intelligence.* Nature Genetics 50:912–919. https://pubmed.ncbi.nlm.nih.gov/29942086
- Lee JJ et al. (2018). *Gene discovery and polygenic prediction from a 1.1-million-person GWAS of educational attainment.* Nature Genetics 51:1132–1142. https://pmc.ncbi.nlm.nih.gov/articles/PMC6393768

**Brain volume heritability & IQ:**
- Pietschnig J et al. (2015). *Meta-analysis of associations between human brain volume and intelligence.* Neuroscience & Biobehavioral Reviews. https://pubmed.ncbi.nlm.nih.gov/26449760
- Moberget T et al. (2022). *GWAS of cerebellar volume.* Communications Biology. https://www.nature.com/articles/s42003-022-03672-7
- Nave G et al. (2020). *The causal influence of brain size on human intelligence.* https://www.nature.com/articles/s41467-020-19378-5 and PMC https://pmc.ncbi.nlm.nih.gov/articles/PMC7440690
- Royal Society "multiverse" meta-analysis (2022). https://royalsocietypublishing.org/rsos/article/9/5/211621/96643/

**Rushton critiques:**
- Cain DJ & Vanderwolf CH (1990). *A critique of Rushton on race, brain size and intelligence.* Personality & Individual Differences. https://www.sciencedirect.com/science/article/abs/pii/019188699090185T
- Lieberman L (2001). *How "Caucasoids" Got Such Big Crania and Why They Shrank.* Current Anthropology. https://www.journals.uchicago.edu/doi/10.1086/318434
- Graves JL (2001). *The Emperor's New Clothes: Biological Theories of Race at the Millennium.* Rutgers Univ. Press. https://archive.org/details/emperorsnewcloth0000grav
- Graves JL (2002). *The misuse of life history theory: J.P. Rushton and P. van der Vyer.* Personality & Individual Differences. https://psycnet.apa.org/record/2001-18581-002
- AABA Statement on Race & Racism. https://bioanth.org/about/aaba-statement-on-race-racism
- Frontiers in Integrative Neuroscience (2023). *Brain morphological variability between Whites and African Americans.* https://pmc.ncbi.nlm.nih.gov/articles/PMC10773238

**Within/between population variation:**
- Lewontin RC (1972). *The Apportionment of Human Diversity.* Evolutionary Biology. 50-year anniversary review: https://royalsocietypublishing.org/rstb/article/377/1852/20200405/108841/

**Admixture mapping:**
- Reich D et al. (2005). *A whole-genome admixture scan finds a candidate locus for MS.* Nature Genetics. https://reich.hms.harvard.edu/sites/reich.hms.harvard.edu/files/inline-files/Reich%20et%20al.pdf
- Cheng CY et al. (2009). *Admixture Mapping of 15,280 African Americans Identifies...* PLoS Genetics. https://journals.plos.org/plosgenetics/article?id=10.1371/journal.pgen.1000490
- Admixture mapping of cognitive function in Hispanic and African American samples (2024). https://pmc.ncbi.nlm.nih.gov/articles/PMC11497725

**Piffer critiques:**
- Piffer D (2019). *Evidence for Recent Polygenic Selection on Educational Attainment and Intelligence.* MDPI. https://www.mdpi.com/2624-8611/1/1/5
- Monte-Carlo critique: https://www.gavinpublishers.com/article/view/evidence-for-recent-polygenic-selection-on-educational-attainment-and-intelligence-inferred-from-gwas-hits-a-replication-of-previous-findings-using-recent-data

**Analogies:**
- Lactase persistence evolution (PMC review): https://pmc.ncbi.nlm.nih.gov/articles/PMC3048992
- Sickle cell balanced polymorphism: https://sickle.bwh.harvard.edu/balpoly.html
- Skin pigmentation SLC24A5: https://pmc.ncbi.nlm.nih.gov/articles/PMC3820762
- Dutch height selection (Turchin 2012): https://reich.hms.harvard.edu/sites/reich.hms.harvard.edu/files/inline-files/2012_NatureGenetics_Turchin_Height_Selection_Supplement.pdf
- Berg & Coop (2019). *Polygenic adaptation on height is overestimated due to uncorrected population stratification.* eLife. https://elifesciences.org/articles/39702

---

## Final Verdict Summary

| Claim | Essay's framing | What literature actually shows | Verdict |
|---|---|---|---|
| 1. PGS predict intelligence across races | Strong genetic claim | PGS have very poor portability; cross-ancestry prediction has not been demonstrated for intelligence and is known to fail for all other complex traits | **FALSE** |
| 2. Brain vol h² ~0.9, IQ r ~0.25 | Causal implication | Numbers approximately right but twin vs. SNP distinction omitted; r=0.24 means R²=0.06 (modest) | **PARTIALLY ACCURATE, MISLEADING** |
| 3. 0.6-1 SD Black-White brain volume gap, survives body-size controls | Strong claim | Does not replicate in modern MRI; rests on discredited Rushton-era cranial/autopsy data | **FALSE / NOT REPLICATED** |
| 4. Lactose/sickle/skin/height as analogies for intelligence | Implies intelligence has same architecture | Disanalogous: oligogenic large-effect with identified population variants vs. highly polygenic tiny-effect with no identified population variants | **MISLEADING DISANALOGY** |
| 5. "Separated populations differ genetically on every trait examined" | Implies intelligence too | Partially true but cherry-picked; Lewontin 85/8/6 ratio shows within-pop variation dominates | **PARTIALLY TRUE, OVERSTATED** |
| 6. Admixture mapping supports genetic hypothesis | Implies strong evidence | Sparse, contested; correlations confounded by SES; no genome-wide-significant local-ancestry loci identified; Piffer analyses don't survive randomization | **NOT SUPPORTED** |

The essay's individual narrow numerical claims are mostly drawn from real literature. The essay's broad conclusion does not follow from those claims. Each inference the essay makes — that PGS port across ancestries, that brain-volume differences replicate, that oligogenic trait analogies generalize to intelligence, that within-population variation is irrelevant, that admixture mapping confirms European-ancestry IQ loci — is contradicted by the mainstream genetics and neuroscience literature.
