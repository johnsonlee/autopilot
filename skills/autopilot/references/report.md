# The evolution report

`AP report <task>` renders `supervisor/<task>/reports/index.html`: one self-contained file,
no script, themes Auto/Light/Dark, every report language switchable in the page.

| Section | Source |
|---|---|
| 1 Executive summary | `analysis.json` + figures computed from the task and ledger |
| 2 Obstacles | sightings; a matrix (obstacle by round) for multi-round tasks, a list otherwise |
| 3 Common and transient | obstacle scope and cause + your attribution |
| 4 Compounding plan | your plans, ranked by leverage |
| 5 Compounding realized | avoided obstacles, lessons recorded, write-backs |
| 6 Appendix | time per round (multi-round), obstacle burn-down, evidence chain |

## Languages

English always. The user's locale language is added automatically (`LANG`, or the macOS
preferred language); add more with `--lang <code>`, for example the language the user writes
in. Bundled chrome dictionaries are in `assets/locales/`. For another language, translate
`assets/locales/en.json` into `<AUTOPILOT_HOME>/supervisor/locales/<code>.json`.

## analysis.json

Write `supervisor/<task>/analysis.json`. Text is a string (shown in every language) or an
object with one string per report language. Backticks mark code; blank lines split paragraphs.

```json
{
  "verdict": "achieved | partial | failed | running",
  "summary": {"en": "What happened, in three or four sentences.", "zh": "..."},
  "attribution": {"en": "Why the obstacles occurred; which are common and why.", "zh": "..."},
  "obstacles": {
    "<key>": {"title": {"en": "...", "zh": "..."}, "cause": {"en": "...", "zh": "..."}}
  },
  "plans": [
    {"title": {"en": "...", "zh": "..."}, "detail": {"en": "...", "zh": "..."},
     "leverage": "high | medium | low",
     "status": "proposed | trial | validated | promoted",
     "obstacles": ["<key>"]}
  ],
  "compounded": [
    {"title": "...", "detail": "...", "evidence": "ledger #00012"}
  ]
}
```

`obstacles` only translates titles and causes recorded with `AP obstacle`. `AP report`
refuses an analysis with unknown keys, invalid values or a missing translation, and says
which. Rank plans by leverage: what removes the most recurring cost for the least effort.
