---
name: report
description: "适用于报告、简报、周报和复盘的撰写、改写与评审，涵盖叙事、论证、信息层级与视觉呈现。Write, revise, or review reports and decision briefs."
---

# What makes a good report

A good report answers the reader’s question in the reader’s terms, and the reader gets the answer on the first reading. A report that is correct but hard to read has not done its job.

## Work out what to cover

1. **The question.** Take it from the original request and the first-hand statement of what was done and why: the purpose, the subject being evaluated, what it is compared with, and which direction counts as success. A measure is not an intent. An intent no source states is reported as unstated.
2. **The coverage model.** From the question, list every subject, measure and condition the answer depends on, and the combinations the reader needs. Do this before looking at what the sources happen to tabulate.
3. **The evidence.** Map each combination to the original evidence. Follow each measure back through the method or code that produced it to the subject that performed the measured operation. Mark a combination without valid evidence as not applicable, missing or not comparable.

Coverage decides what is complete. It does not decide what is shown first.

## Ask the same questions of every change

A report that evaluates a change keeps one frame, whatever the project, so that readers find the same answers in the same place:

1. **Is the stated problem solved?** The problem is the one the change claims to address, in its own words.
2. **Is existing behaviour affected?** What worked before is checked, and anything that got worse or was not checked is named.
3. **For an optimisation: which core measures improved, and by how much?** Core measures are the ones the change’s users decide by.

Every question that applies is answered on the first screen, in this order, one line each. None is left to the detail. The kind of change decides which answer the one chart shows: whether a new feature does what it claims, whether a fault is gone, or the core measures of an optimisation.

The frame is a set of questions, never a form. A question that does not apply is left out, and no heading, table or measure appears without evidence that belongs under it.

## Judge size, not direction

A number that moved the wrong way is not yet a regression, and one that moved the right way is not yet a gain. A difference is judged on four things together:

- how large it is in absolute terms;
- how much the samples vary without any change;
- what it means in actual use;
- any threshold the sources state. A threshold nobody stated is not invented.

A difference inside the normal variation is reported as no detectable change. A small unfavourable difference does not outweigh a large verified gain, and a verdict weighs both. A stated threshold is different: a breach on one measure is a failure whatever another measure gained, and measures are never traded against it. A real failure is stated plainly and never softened.

## Show it in three layers

- **First screen.** The question, a one-line answer to each question that applies, the one chart that best separates the possible answers, and what a reader must know before relying on the result: the conditions it holds under and any limit that would change the decision to use it. These are as prominent as the answers. No method, background or jargon.
- **Quick read.** One conclusion and one chart per page, and nothing else. The conclusion is the heading.
- **Detail.** Everything in the coverage model: notes, evidence, further comparisons, exact figures in tables, the method and the sources. It opens on request and stays out of the quick read.

Before a figure goes on the first screen or a quick-read page, apply the removal test: if this figure were taken out, which actual choice would change? A figure with no answer goes to the detail. An unfavourable change passes only when the report can name the function, the scale of use or the commitment it affects. A relative percentage or a direction alone does not pass. The report shows what passed, not the test.

Charts carry the point and tables serve lookup. When a layer grows, content moves down a layer. Type and spacing are never shrunk to make it fit.

Every chart:

- has a title that says what was measured and its extent: where the measured operation starts and where it ends;
- has one group per subject. Records filed under different labels that trace to the same subject are merged into that one group;
- has its values written on the marks;
- shows order in time only from verified dates and relations.

## Name each subject

Each name denotes exactly one subject, and a reader can tell which from its words alone. A subject keeps that one name everywhere, including on both sides of a difference.

The name the audience already uses comes first: a release name, a branch name or a change number readers say to each other. A familiar name that could mean two things here takes the shortest qualifier readers would recognise. A prefix that all names share is dropped. References nobody says aloud, such as hashes and paths, are locators and belong in the detail. The same holds for evidence: a test, a run or a data set is called what its users would call it, by what it exercises.

What a subject is, and how it differs from the others, is defined once, from a difference that was verified. A version, a condition and a role are different things.

## Claim only what the evidence supports

- **Subjects.** How a record is filed, grouped, titled or ordered does not show which subject produced it. Records that trace to the same subject under the same conditions are repeated observations of one subject: they show its variation and support no difference.
- **Comparisons.** A difference needs evidence about both subjects, taken under conditions that differ only in what the question asks about. A disturbed measurement supports no difference, ranking or verdict against a threshold.
- **Gaps.** Missing evidence is reported as missing. It never becomes “no change”, “no effect” or “no difference”. When decisive evidence is missing, that gap is the answer.
- **Causes.** What is known to differ between two subjects does not by itself explain a measured difference. A cause is named only when the evidence isolates it. Otherwise the report states the observed difference and leaves its cause open.
- **Purpose.** Evidence that the stated purpose was achieved stays separate from checks that nothing else got worse. A comparison subject doing better or worse is not the evaluated subject’s achievement or failure.
- **Layout.** Values side by side, on a shared axis, in rank order or in contrasting colors read as a comparison. A difference, a percentage, a threshold line or a highlight reads as a verdict. Each appears only where the evidence supports that reading; where it does not, the gap is stated in words and nothing is ranked.
- **Consistency.** The first screen, every chart, each difference, any translation and the detail agree on the subjects, their names, the values and the limits. Summaries and translations keep the source’s meaning and degree of certainty.

## Test it on a reader who has not seen the sources

1. From the first screen alone, can they restate the answer to each question that applies, and what they must know before relying on it?
2. From each chart alone, can they say what was measured and from where to where, which subject has which value, what differs and what is missing?
3. Does each chart have exactly as many groups as there are subjects for that measure, and does each quick-read page hold one heading and one chart?
4. With the detail open, can they trace every figure to its source?

A report passes when the answer to all four is yes. To review a report, run the same test and cite the place each one fails.
