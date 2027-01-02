---
name: report
description: "适用于报告、简报、周报和复盘的撰写、改写与评审，涵盖叙事、论证、信息层级与视觉呈现。Write, revise, or review reports and decision briefs."
---

# What makes a good report

A good report answers the reader’s question in the reader’s terms, and the reader gets the answer on the first reading. A report that is correct but hard to read has not done its job.

## Work out what to cover

1. **The question.** Take it from the original request and the first-hand statement of what was done and why: the purpose, the subject being evaluated, what it is compared with, and which direction counts as success. A measure is not an intent. An intent no source states is reported as unstated. The request also fixes what the report is for: a review, when the reader still has a decision to make, or a result, when they want to know how something already decided turned out.
2. **The coverage model.** From the question, list every subject, measure and condition the answer depends on, and the combinations the reader needs. Do this before looking at what the sources happen to tabulate.
3. **The evidence.** Map each combination to the original evidence. Follow each measure back through the method or code that produced it to the subject that performed the measured operation. Mark a combination without valid evidence as not applicable, missing or not comparable.

Coverage decides what is complete. It does not decide what is shown first. What the report is for fixes the primary comparison, and its result goes on the first screen. Every other comparison answers its own question only, and a gain that spans several changes is not credited to one of them.

## Evaluate a change the same way every time

The target project’s own questions are answered where they fit what the report is for: its template and requirements for that purpose, in the project or supplied with the request. The detail answers every such item in the project’s order and words, including those set in its notes: the conditions for verification, the reasons for an exclusion and the final verdict. Where the project asks nothing, or less, the detail still covers the goal, the operations affected with their evidence, whether the comparison is fair, the gains, costs and effect in actual use, and the gaps.

Whatever the project, the first screen gives these answers, in this order, one line each:

1. **The verdict or the outcome.** In a review: whether the change can be accepted, and what blocks it. In a result: the verifiable outcome and what it means for the reader. There the criteria mark how far the evidence reaches. “Passed” or “not yet passed” does not stand in for the outcome, and missing evidence narrows the conclusion without reopening the decision.
2. **Is the stated problem solved?** The problem is the one the change claims to address, in its own words.
3. **Did existing functions regress?**
4. **Did performance regress, and did any core measure change in a way that matters?** Core measures are the ones the change’s users decide by. Existing performance gets its own verdict first. Then each core measure that changed materially is named with its size, gain or loss; a change can bring both. Where none did, the line says no material change, or cannot be judged.

A regression answer is one of three: regressed, not regressed, or cannot be judged. It states what it covers and rests on a comparison of the old behaviour before and after the change. Without a baseline it is “cannot be judged”, with the missing baseline named. That the change runs, that the new capability works, or how many cases passed says nothing about regression.

“No material change” and “cannot be judged” are different answers. The first needs evidence that the difference is negligible. The second says the evidence is missing.

An item without evidence is answered “cannot be judged”, and one that does not apply says why. No heading, table or measure appears without evidence under it, and the empty form is never copied.

## Decide which numbers matter

Gains and losses are judged alike. A direction alone makes neither a gain nor a regression. A difference is material when the report can say what it changes for the reader’s decision, or when it breaches a requirement the sources state. That is judged on four things together:

- how large it is in absolute terms;
- how much the samples vary without any change;
- what it means in actual use;
- any threshold the sources state. A threshold nobody stated is not invented.

A difference inside the normal variation is no detectable change. A stated threshold is never traded against other measures: a breach is a failure. A real failure is stated plainly.

A figure reaches the first screen or a quick-read page only if it is material. The removal test decides: taken out, which actual choice would change? The report must be able to name the function, the scale of use or the commitment affected. A direction, a relative percentage or a small absolute value with no stated consequence stays in the detail, whether it is favourable or not.

## Show it in three layers

- **First screen.** One main conclusion, the first line: the one thing that matters most to the reader, not a list of measures. Next to it, the limit that would change the decision. Then the other answers, one visual level below and short enough to be read together with the one chart that best separates the possible answers. Emphasis marks the shortest phrase that needs it. Repeated conditions, explanation, method and background go to the detail.
- **Quick read.** One conclusion and one chart per page, and nothing else. The conclusion is the heading.
- **Detail.** Everything in the coverage model: the project’s items, evidence, further comparisons, exact figures in tables, the method and the sources. It opens on request and stays out of the quick read.

Charts carry the point and tables serve lookup. Check the first screen on the device the reader will use: the conclusion, its limit and the chart are visible together. When space runs out, repeated content goes first, then content moves down a layer. Type and spacing are never shrunk to make it fit.

Every chart:

- has a title that says what was measured and its extent: where the measured operation starts and where it ends;
- has one group per subject. Records filed under different labels that trace to the same subject are merged into that one group;
- has its values written on the marks;
- shows order in time only from verified dates and relations.

Subjects follow a relation the reader can check, and versions follow the direction in which they are known to have evolved. The same subjects keep the same order in every chart, table and detail, and a missing one leaves the rest in place. An order with no evidence behind it implies no relation, and the recorded order of sampling is never rearranged.

## Name each subject

Each name denotes exactly one subject, and a reader can tell which from its words alone. A subject keeps that one name everywhere, including on both sides of a difference.

The name the audience already uses comes first: a release name, a branch name or a change number readers say to each other. A familiar name that could mean two things here takes the shortest qualifier readers would recognise. A prefix that all names share is dropped. References nobody says aloud, such as hashes and paths, are locators and belong in the detail. The same holds for evidence: a test, a run or a data set is called what its users would call it, by what it exercises.

What a subject is, and how it differs from the others, is defined once, from a difference that was verified. A version, a condition and a role are different things.

## Claim only what the evidence supports

- **Subjects.** How a record is filed, grouped, titled or ordered does not show which subject produced it. Records that trace to the same subject under the same conditions are repeated observations of one subject: they show its variation and support no difference.
- **Comparisons.** A difference needs evidence about both subjects, taken under conditions that differ only in what the question asks about. A disturbed measurement supports no difference, ranking or verdict against a threshold. A comparison subject doing better or worse is not the evaluated subject’s achievement or failure.
- **Gaps.** Missing evidence is reported as missing. It never becomes “no change”, “no effect” or “no difference”. When decisive evidence is missing, that gap is the answer.
- **Causes.** What is known to differ between two subjects does not by itself explain a measured difference. A cause is named only when the evidence isolates it. Otherwise the report states the observed difference and leaves its cause open.
- **Layout.** Values side by side, on a shared axis, in rank order or in contrasting colors read as a comparison. A difference, a percentage, a threshold line or a highlight reads as a verdict. Each appears only where the evidence supports that reading; where it does not, the gap is stated in words and nothing is ranked.
- **Consistency.** The first screen, every chart, each difference, any translation and the detail agree on the subjects, their names, the values and the limits. Figures are computed from the original values and rounded once, when shown. Summaries and translations keep the source’s meaning and degree of certainty.

## Test it on a reader who has not seen the sources

1. From the first screen alone, can they restate the verdict or the outcome, each answer that applies, and what they must know before relying on it?
2. From each chart alone, can they say what was measured and from where to where, which subject has which value, what differs and what is missing?
3. Does each chart have exactly as many groups as there are subjects for that measure, and does each quick-read page hold one heading and one chart?
4. With the detail open, can they trace every figure to its source and find the answer to every item the project asks?

Before that test, check the order yourself: fix the order of the subjects once, from the evidence, then compare the actual rows or columns of every chart and table with it. Where one differs, reorder it and move each value with its subject. Records of sampling keep their original order.

A report passes when the answer to all four is yes. To review a report, run the same test and cite the place each one fails.
