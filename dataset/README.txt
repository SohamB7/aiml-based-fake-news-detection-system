Dataset folder
==============

Not needed to run the app (trained model is in ../model/).
Needed only to retrain:  py train_model.py --combined
Dataset files are large, git-ignored and NOT redistributed here.
Exact counts for the shipped model: ../model/metrics.json
("training_data").

Verified sources
----------------
Name        ISOT Fake News Dataset
Source      Kaggle: clmentbisaillon/fake-and-real-news-dataset
            Reuters real articles + fake sites flagged by
            PolitiFact/Wikipedia; approx 2016-2017.
License     CC BY-NC-SA 4.0 (Kaggle listing).
Size        44,919 raw (23,502 fake + 21,417 real);
            38,379 cleaned; 30,703 train / 7,676 test.
Labels      True.csv = real (0), Fake.csv = fake (1).
Leakage     Cleaned, empty/duplicate rows removed, stratified
            80/20 split (random_state=42). Test never trained on.

Name        WELFake
Source      Zenodo record 4561253 (Verma et al.); merge of Kaggle,
            McIntire, Reuters and BuzzFeed Political datasets;
            approx 2015-2018, exact range not documented.
License     Not stated in the Zenodo record text retrieved;
            check the record before any redistribution.
Size        72,134 articles (35,028 real + 37,106 fake per source);
            72,112 after cleaning.
Labels      File label 0 = real, 1 = fake, verified from class
            counts and content. (The Zenodo description line states
            the reverse and appears swapped.)
Leakage     4,532 exact + 4 first-200-character matches against the
            ISOT test set removed; 7,688 duplicates removed.
            A 2,000-row held-out benchmark (sampled from rows novel
            vs ISOT train) is excluded from training.

Name        LIAR
Source      UCSB (Wang, ACL 2017); PolitiFact statements,
            approx 2007-2016. Official train/valid/test TSVs.
License     Research purposes only; original sources retain
            copyright (dataset README).
Size        12,836 statements; mapping A keeps 9,162 train+valid
            and 1,002 test.
Labels      Mapping A: true/mostly-true = real (0);
            false/pants-fire/barely-true = fake (1);
            half-true excluded as ambiguous.
Leakage     Official test never trained on; 4 pool rows exactly
            matching test statements removed.

Name        FEVER (dev) - EVALUATION ONLY
Source      fever.ai shared-task dev file; Wikipedia-derived
            claims (2018 dataset).
License     Wikipedia terms / CC BY-SA 3.0 fallback.
Size        19,998 dev claims; balanced 2,000 sample scored.
Labels      SUPPORTS = real (0), REFUTES = fake (1),
            NOT ENOUGH INFO excluded.
Why eval    SUPPORTS/REFUTES is claim entailment against Wikipedia,
            not news real/fake; training on it would teach claim
            style, not news style. Never trained on.

Name        FakeNewsNet titles - EVALUATION ONLY
Source      GitHub KaiDMML/FakeNewsNet CSVs (GossipCop +
            PolitiFact), approx up to 2018.
License     Complete dataset not distributable (publisher
            copyright); distributed CSVs carry titles/IDs only.
Size        23,196 titles; balanced 2,000 sample scored.
Labels      Real files = real (0), fake files = fake (1).
Why eval    Titles only, no article body; social data would need
            platform API keys. Never trained on.

Files to place here for retraining
----------------------------------
Required:  isot_train.csv, isot_test.csv (cleaned text,label;
           if absent, ISOT is downloaded from a Hugging Face
           mirror and split the same way),
           WELFake_Dataset.csv, liar_dataset.zip
Optional:  fever_dev.jsonl, gossipcop_fake.csv,
           gossipcop_real.csv, politifact_fake.csv,
           politifact_real.csv (benchmark slices only)

Honest scope
------------
Labelled historical data only. This is not, and cannot be, "all
real and fake news published till date": no such labelled archive
exists (copyright/paywalls; unlabelled text cannot train a
classifier). Current news is handled at check time by the app's
Live Web Check, not by training.

Candidate datasets evaluated (12 Dec 2026) - NOT adopted
-------------------------------------------------------
Protocol: same TF-IDF (20k, 1-2 grams) + Logistic Regression C=8,
same 83,767-row pool, candidates added after exact-text dedup
against every benchmark slice (ISOT test, WELFake held-out, LIAR
test, FEVER dev sample, FakeNewsNet titles, probe) and against
each other. Balanced accuracy per slice; macro5 = mean of the five
original held-out slices, macro7 adds IFND held-out + LIAR2 test.
A same-code retrain of the current pool scored macro5 0.7124 /
demo 91.95% fake, 97.45% real (library-version drift vs the
shipped 0.7136 / 89.58% / 97.35%), so candidates are compared
against that retrain, not the shipped file.

Name        IFND (Indian Fake News Dataset)
Source      Sharma & Garg, Complex & Intelligent Systems 2023
            (PMC8520332); Indian headlines/statements 2013-2021,
            real scraped from Indian outlets, fake from fact-check
            sites PLUS an "intelligent augmentation" algorithm that
            synthesises fake statements. Downloaded no-key from a
            Hugging Face mirror (rathore11/IndianNews, IFND.csv).
License     Paper is CC BY 4.0; the mirror claims Apache-2.0, but
            no clear dataset licence from the authors was found and
            headlines remain publisher copyright. Verify before use.
Size        56,714 rows (37,800 TRUE / 18,914 Fake); 48,431 after
            cleaning/dedup (32,766 / 15,665). Median 12-13 words:
            headlines, not articles. 2,000 held out (1,000/class).
Labels      TRUE = real (0), Fake = fake (1).
Result      Balanced add (29,330 rows): macro5 0.7042 (down),
            macro7 0.7331, IFND held-out 0.9360, probe 0.7000
            (true 0.700 / false 0.700), demo 98.42 / 97.55,
            Sachin claim 45.07% fake. Indian short claims improve,
            general slices fall (LIAR 0.5535, WELFake 0.9430), and
            the held-out score is inflated by augmented-fake style
            shared between train and held-out rows.

Name        LIAR2
Source      Xu & Kechadi, IEEE Access 2024; github.com/chengxuphd/
            liar2 (Apache-2.0 repo), ~23k PolitiFact statements.
            Statement text only: the justification field is the
            fact-check explanation and was NOT used (leakage).
Size        22,962 statements; mapping A (labels 4/5 real, 0/1/2
            fake, 3 half-true excluded) keeps 17,299 train+valid
            and 1,925 test. 6,168 pool rows already in the current
            pool and 703 matching benchmark slices (original LIAR
            overlap, incl. LIAR test) were removed; 10,427 added.
Result      macro5 0.7194 (up), macro7 0.6976, LIAR test 0.6168,
            but probe collapses to 0.4833 (true claims 0.067) and
            the Sachin claim worsens to 81.54% fake. Rejected alone.

Name        FEVER train (previously evaluation-only)
Source      fever.ai train.jsonl, no key. SUPPORTS = real (0),
            REFUTES = fake (1), NOT ENOUGH INFO excluded;
            Wikipedia claim entailment, not news real/fake.
License     Wikipedia terms / CC BY-SA 3.0 fallback.
Size        145,449 labelled claims; 102,220 after dedup; balanced
            20,000 sample (10,000/class, seed 42) added, deduped
            against the FEVER dev benchmark sample.
Result      macro5 0.7346, macro7 0.7120, FEVER dev 0.6680, probe
            0.6500, demo 80.81 / 98.39. Most of the macro gain is
            the FEVER-dev slice itself (same distribution as the
            added training data), so it overstates news gains.

Name        CoAID (COVID-19 healthcare misinformation)
Source      github.com/cuilimeng/CoAID, latest snapshot news files;
            no licence stated in the repo.
Size        953 usable rows (922 real / 31 fake): severely
            imbalanced, COVID-only, scraped content is noisy.
Result      macro5 0.7106 (down). Rejected: too small/imbalanced.

Name        FakeNewsNet (full) / Fakeddit - not tried as training
Why not     FakeNewsNet full text/social data is not distributable
            (publisher copyright, Twitter policy) and collection
            needs Twitter API keys; titles stay evaluation-only.
            Fakeddit labels are distant supervision by subreddit
            (satire/manipulated counted fake), Reddit titles only,
            academic-use licence: label meaning does not match
            news real/fake.

Combined candidate (IFND balanced + LIAR2 + FEVER 20k, 143,524
rows): macro5 0.7378, macro7 0.7576, probe 0.6833 (true 0.633 /
false 0.733), demo 96.85 / 96.03, Sachin 40.52% fake; but ISOT
0.9736, WELFake 0.9305 and LIAR2 test 0.6976 all fall vs the
current retrain, and the macro gain is concentrated in the
same-family FEVER-dev and IFND held-out slices. On independent
slices (ISOT/WELFake/LIAR/FakeNewsNet) it is 0.7561 vs 0.7617.

Adoption decision: KEEP the shipped 83,767-row model. The combined
candidate is promising for Indian short claims, but its headline
gain is same-family-driven, IFND fake data is synthetically
augmented with an unclear dataset licence, and adopting it would
change every verified demo/metric number days before evaluation.
Revisit after evaluation once IFND licensing is verified; the
protocol above is the rerun recipe. Full numbers:
../model/metrics.json -> candidate_evaluation.
