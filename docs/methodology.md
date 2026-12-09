# Trend detection method

> **Status: implemented in Phase 2 (`src/marketintel/analysis/`), checked on synthetic data only.**
> Every threshold and weight below is a **hypothesis to be tested**, not a finding. No live
> provider data is part of this repository, so nothing here has been checked against real games.
> Section 11.5 reports what the synthetic checks showed, including where the method did badly.

This document is both the specification the code was built against and the description of what
it does. Thresholds live in `config/settings.toml` under `[method]` (defaults in
`analysis/params.py`), and every score run stores the method version and the values it used.
Where the original plan left something undecided, [section 13](#13-decisions-on-the-points-the-plan-left-open)
records what was decided and why.

## 1. What the method is for

The tool should point at games whose player counts are **changing in an interesting way**
(starting to grow, growing steadily, fading, coming back), early enough to be useful, and say
plainly how much evidence is behind each claim. It should not simply rank games that are
already big.

The only measurement it works from is **concurrent players** (CCU: how many people are in a
game at once), as reported by a third-party tracker, plus a few counters (visits, favourites,
likes) and chart positions.

## 2. Words used here

| Term | Meaning |
|---|---|
| CCU | Concurrent players. An hourly bucket stores the average CCU for that hour. |
| Bucket | One stored value: an hour (`resolution = 'hour'`) or a day (`'day'`). |
| Hourly game | A game we hold hourly buckets for (the "hot" tier, at most 120 games). |
| Daily-only game | A game we hold only the vendor's daily points for (the "warm" tier, at most 400). |
| Day *t* | Today, in UTC. It is incomplete, so it is never used. Day *t*−1 is yesterday. |
| R, B | The recent window and the baseline window (section 5). |
| k | The damping constant, 100 CCU by default (section 7.1). |
| As known at T | The data exactly as our database held it at time T (ADR 0003). |

## 3. Time base

- All times are **UTC**. A day runs from 00:00 to 24:00 UTC.
- **Only complete days count.** Today is always excluded.
- One game's windows are always computed **within one source**. Values from two providers are
  never mixed in the same comparison (`source` is part of every key, ADR 0003).
- **Missing data stays missing.** A missing bucket is never treated as 0 and never filled in by
  interpolation. A stored 0 means the provider reported zero players.

A UTC day matches nobody's local day (an evening in the Americas straddles UTC midnight). It
is consistent from day to day, which is what comparisons need.

## 4. Coverage is checked per resolution

A value is only used if the data behind it is complete enough. The rule depends on resolution:

| Resolution | A day is valid when | Used for |
|---|---|---|
| Hourly | at least **18 of its 24** hourly buckets exist | everything, including early signals |
| Daily (vendor's daily point) | the vendor's point for that day exists, with acceptable gaps | daily categories only, flagged "lower resolution" |

- **Daily-only games are never eligible for a category that needs hourly data.** In practice
  that is the Early signals category.
- Hourly games and daily-only games are never silently ranked as equals. Each result carries
  its resolution and a confidence field.
- A day that fails its rule is **absent** from every calculation. It is not repaired.

Why 18 of 24: a day with a few missing hours is still informative, but a day with half its
hours missing mostly measures *which* hours were recorded (see section 6).

## 5. Windows

### 5.1 Recent window R and baseline window B

- **R** = days *t*−1, *t*−2, *t*−3 (the last three complete days).
- **B** = days *t*−8, *t*−9, *t*−10 (the same three weekdays, one week earlier).

**Why the same weekdays.** Roblox traffic has a weekly rhythm: weekends are busier. If the two
windows cover different weekdays, the rhythm shows up as fake growth or fake decline.

Worked example. A game has a perfectly flat audience: 1,000 CCU on weekdays and 1,150 on
Saturday and Sunday. Today is Monday.

| Comparison | Recent | Baseline | Looks like |
|---|---|---|---|
| Naive: last 3 days vs the 3 days before | Fri, Sat, Sun = (1,000 + 1,150 + 1,150) / 3 = **1,100** | Tue, Wed, Thu = **1,000** | +10 % "growth" |
| Anchored: R vs B | Fri, Sat, Sun = **1,100** | previous Fri, Sat, Sun = **1,100** | no change (correct) |

What this costs: R against B measures change **week over week**. A game that jumped two weeks
ago and has been level since shows no growth here (the slope in section 7.3 covers that), and a
three-day mean is noisier than a seven-day mean.

### 5.2 The early-signal window

A game with less than ten days of data has no B window. For those games only:

- **Early signal = the last 24 hours against the 24 hours before that**, compared on matching
  hours of the day (section 6.2).
- It needs **at least 48 hours of hourly data, with at least 18 matched hours**.

This window cannot cancel the weekly rhythm, because there is no earlier week to compare with.
Saturday measured against Friday will look like growth for most games. Market-relative growth
(section 7.7) removes part of that effect, not all of it.

### 5.3 Minimum history

Each kind of result states the least data it needs. Below that, the result is not computed.

| Data held for the game | What may be computed |
|---|---|
| Less than 48 hours of hourly data | Observations only (raw values, chart positions) |
| At least 48 hours hourly, at least 18 matched hours | Early signal only |
| At least 10 valid days | Growth scores (R against B) |
| At least 14 valid days | Sustained-trend tests (slope, up-days, acceleration) |
| At least 28 valid days | Established and resurgence tests |

A newly promoted hourly game is back-filled with up to 30 days of history in one request, so it
can qualify for the longer tests on its first day. That back-fill must be **excluded from
backtests** (section 11.4).

### 5.4 Which day is "day t"

Only complete days count, and each game's history is fetched once a day. So for much of the
day, yesterday is **not complete in the database yet** (it stops at the hour of the last
fetch). If every game were anchored on today's midnight, most would have no recent window.

Rule: day *t* is the **latest midnight for which at least 80 % of followed games already have a
valid day *t*−1**, looking back at most three days. Every game in one scoring run uses the same
day *t*, and the run records which day it used. The cost is freshness: results can describe
windows that ended up to a day earlier than the calendar would allow.

## 6. Matched slots: comparing like with like

Player counts swing through the day. If one window is missing its quietest hours, its average
goes up although nothing changed.

Worked example. A flat game has 50 CCU for 6 night hours and 150 CCU for the other 18 hours.

- A complete day averages (6 × 50 + 18 × 150) / 24 = **125**.
- If 4 night hours are missing, the remaining 20 hours average (2 × 50 + 18 × 150) / 20 = **140**.
- Compared carelessly, 140 against 125 looks like **+12 %**. Nothing happened.

The fix is to compare only time slots that exist in **both** windows.

### 6.1 Hour-of-week slots (R against B)

Every hour in R has a partner in B exactly 7 days (168 hours) earlier: the same hour of the
same weekday. Three days give up to 72 pairs.

- R and B are the means over **only the pairs where both hours exist**.
- The **matched share** (pairs used ÷ 72) is stored with the result.

For daily-only games the same idea applies to days: day *t*−*i* is paired with day *t*−*i*−7,
and only pairs where both days are valid are used (up to 3 pairs).

### 6.2 Hour-of-day slots (early signal)

Each of the last 24 hours is paired with the hour exactly 24 hours earlier. Only pairs where
both exist are used, and at least **18 of the 24** pairs must exist.

In the example above, matching compares the same 20 hours on both sides: 140 against 140, no
change.

## 7. The math

Each formula has a one-line plain-English meaning and a small worked example. `ln` is the
natural logarithm.

### 7.1 Damped growth

```
G = ln( (R + k) / (B + k) )        k = 100 CCU (configurable)
```

**In plain English:** the growth rate, with small games turned down so that tiny numbers
cannot produce huge percentages.

| Case | B | R | Undamped ln(R/B) | G |
|---|---|---|---|---|
| Tiny game, ×10 | 5 | 50 | 2.303 | ln(150 / 105) = **0.357** |
| Large game, ×2 | 1,000 | 2,000 | 0.693 | ln(2,100 / 1,100) = **0.647** |
| Large game, halved | 2,000 | 1,000 | −0.693 | ln(1,100 / 2,100) = **−0.647** |

Without damping, 5 → 50 would outrank 1,000 → 2,000 by more than three to one. With it, the
larger game ranks higher. Useful properties: G is 0 for no change, a decline is the exact
negative of the matching rise, and it is defined when R or B is 0.

A consequence worth knowing: because of k, "G ≥ ln 2" means `R ≥ 2B + 100`, which is slightly
**more** than doubling. A game going from 1,000 to 2,000 scores 0.647 and does not pass a
threshold of ln 2 ≈ 0.693; it would need 2,100. A game at B = 400 needs R ≥ 900.

### 7.2 Signed-log absolute change

```
A = R − B
S = sign(A) × log10(1 + |A|)
```

**In plain English:** how many players were gained or lost, squashed so that one enormous game
does not drown out everything else.

| B → R | A | S |
|---|---|---|
| 5 → 50 | +45 | log10(46) = **1.66** |
| 1,000 → 2,000 | +1,000 | log10(1,001) = **3.00** |
| 800 → 500 | −300 | −log10(301) = **−2.48** |
| no change | 0 | **0** |

G and S answer different questions (how fast, and how many), so both are kept.

### 7.3 Theil–Sen slope (sustained growth)

Take the daily values for the last 14 days, transform each to `y = ln(daily + k)`, compute the
slope between **every pair** of days, and take the **median** of those slopes.

**In plain English:** the typical day-to-day growth rate, found in a way that one freak day
cannot bend.

Worked example with 5 days (the real window is 14). Day 4 is a one-day spike.

| Day | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| Daily CCU | 100 | 120 | 140 | 900 | 180 |
| y = ln(CCU + 100) | 5.298 | 5.394 | 5.481 | 6.908 | 5.635 |

The 10 pairwise slopes `(y_j − y_i) / (j − i)`, sorted:

```
−1.273, 0.077, 0.080, 0.084, 0.087, 0.091, 0.095, 0.536, 0.757, 1.427
```

The median is the mean of the 5th and 6th values: (0.087 + 0.091) / 2 = **0.089 per day**,
about +9 % a day, which matches the steady days. An ordinary least-squares line through the
same points gives 0.219 per day (about +24 % a day), because the spike drags it upward.

**Share of up-days** is reported next to the slope: of the day-to-day changes in the window,
the fraction that went up. The default test is at least 9 of 14 (about 64 %).

### 7.4 Robust z-score (spike detection)

```
z = (x − median) / (1.4826 × MAD)
MAD = median of |each value − median|
```

**In plain English:** how unusual a day is compared with the game's normal days, measured so
that the unusual day does not get to redefine "normal".

Worked example. Seven daily values: 200, 210, 190, 205, 195, 200, **600**.

- Median = 200. Absolute deviations: 0, 10, 10, 5, 5, 0, 400. Their median (MAD) = 5.
- Robust z of the 600 day = (600 − 200) / (1.4826 × 5) = 400 / 7.41 = **54**. Clearly a spike.
- The ordinary z-score (mean 257, standard deviation 151) gives only **2.3**, because the
  spike inflates the very standard deviation it is measured against.
- An ordinary day, 210, has robust z = 10 / 7.41 = **1.3**.

If more than half the values are identical, MAD is 0 and z is undefined. In that case no
z-score is reported.

**What the z-score is applied to.** Applied to raw daily values, every Saturday of a normal
game looks unusual, because weekends are busier. So the method first turns each day into its
**week-over-week change**, `x(d) = ln((day d + k) / (day d−7 + k))`, which compares a day with
the same weekday a week earlier, and takes the robust z-score of those. The spread has a floor
of 0.05, so that a very steady game does not call a 2 % wobble extreme.

- A day is **elevated** when z ≥ 3.5.
- A **spike** is a run of elevated days that peaked at z ≥ 6, lasted at most 5 days, and has
  ended. (A lasting step-up stays elevated for exactly 7 days, until the week-earlier day is
  high too, so it is not mistaken for a spike.)
- A jump that is still going is **not** called a spike. It is flagged "unconfirmed" until it has
  **held 5 days**: each of the last 5 days at least about 10 % above the same weekday a week
  earlier.
- With fewer than 10 week-over-week values the check is not possible, and the game's
  confidence is marked low.

### 7.5 Acceleration

```
acceleration = (Theil–Sen slope of the last 7 days) − (Theil–Sen slope of the 7 days before)
```

**In plain English:** is growth speeding up or slowing down?

Worked example: the slope was 0.02 per day (about +2 % a day) and is now 0.06 per day (about
+6 % a day). Acceleration = 0.06 − 0.02 = **+0.04**: growth is speeding up. Note that this
needs 14 valid days, and that a slope from 7 points is noisy.

### 7.6 Early signal

```
E = ln( (R24 + k) / (P24 + k) )
```

`R24` is the mean CCU over the matched hours of the last 24 hours and `P24` the mean over the
same hours of the day before.

**In plain English:** damped growth (7.1), day over day, for games too new for anything else.

Worked example: 20 matched hours average 180 now and 120 the day before.
E = ln(280 / 220) = **0.241**. It is positive, the 20 matched hours pass the 18-hour rule, and
180 is above the floor of 30, so the game may be listed as an early signal if it is new enough.

### 7.7 Market index and market-relative growth

A platform-wide event or holiday lifts almost every game. To tell a game's own growth from
the tide, we need an index of the whole market.

Simply summing the CCU of "the top 1,000" each day does not work, because the list's members
change: a game entering the list adds its whole player count to the sum although nobody new
started playing Roblox. So the index is a **chain-linked matched panel**:

```
panel(d) = games in the top 1,000 on BOTH day d−1 and day d
link(d)  = (sum of panel CCU on day d) / (sum of the same games' CCU on day d−1)
index(d) = index(d−1) × link(d)            index starts at 100
```

**In plain English:** each day, measure the change only among games that were there on both
days, then multiply the daily changes together.

Worked example.

| Game | Day 1 | Day 2 | Day 3 |
|---|---|---|---|
| A | 50,000 | 55,000 | 57,000 |
| B | 30,000 | 30,000 | 29,000 |
| C | 20,000 | 19,000 | 19,000 |
| D (leaves after day 1) | 5,000 | not in list | not in list |
| E (enters on day 2) | not in list | 12,000 | 13,000 |

- Day 2: panel = A, B, C. Sum 100,000 → 104,000. link = 1.04. **index = 104.0.**
- Day 3: panel = A, B, C, E. Sum 116,000 → 118,000. link = 1.0172. **index = 104.0 × 1.0172 = 105.8.**
- A naive sum of everything listed would go from 105,000 on day 1 to 116,000 on day 2,
  **+10.5 %**, most of which is only E replacing D.

Market-relative growth is then:

```
G_market   = ln( mean index over the R days / mean index over the B days )
G_relative = G − G_market
```

Example: a game has G = 0.647 while the index rose 8 % between B and R, so
G_market = ln(1.08) = 0.077 and G_relative = 0.647 − 0.077 = **0.570**.

What the index leaves out, on purpose: a game's first day in the list and its last day before
leaving are not counted. It measures like-for-like change, which is the right thing to subtract
but is not "total Roblox players".

### 7.8 Inferred session length (an engagement proxy)

```
average session (minutes) ≈ average CCU × 1,440 / visits per day
```

**In plain English:** if few visits keep many people online, each visit must be long.

Example: 500 average CCU and 36,000 visits a day give 500 × 1,440 / 36,000 = **20 minutes**.
This rests on a steady-state assumption (Little's law) and on visits meaning what we think
they mean, so its evidence level is `inferred`, never `observed`.

## 8. Confounders, and what the method does about each

| Confounder | Why it misleads | Handling | What remains |
|---|---|---|---|
| **Update bumps** | A game often jumps for a few days after an update, then falls back. | A rise that began within 72 hours after a known update (a change in `updated_on_roblox`, or a change event) is labelled "update bump" until it has held 5 days. While labelled, it is kept out of Sustained growth and its ranking score is halved. | The label means "happened near an update", not "caused by it". Frequently updated games are near an update most of the time. We may also learn about an update days late. |
| **Platform-wide swings** | Holidays and events lift everything. | Market-relative growth `G − G_market` (7.7). | The index covers only the top 1,000 and only days we collected. A swing that hits one genre is not removed. |
| **Coverage differences** | Hourly games and daily-only games are measured differently. | Per-resolution validity (section 4), a resolution flag and a confidence field. Daily-only games are barred from hourly categories. | A daily point is the vendor's own average; we cannot see how many readings went into it. |
| **Missing hours** | Averages shift with which hours were recorded. | Matched slots (section 6), and the matched share is stored. | A low matched share still gives a number, just a weaker one. |
| **Weekly rhythm** | Weekends look like growth. | Same-weekday anchoring (5.1). | The early signal cannot do this (5.2). Daily slopes over 14 days cover two full weeks but still contain the weekly wave. |
| **Sampling bias** | We only see games that appear on a list, in a search sweep or on a chart. | Every ranking says "among tracked games" and shows its sample size and coverage. | Nothing can be said about games we never saw. |
| **The vendor's 14-day hiding** | CCUCheck hides games for 14 days after it finds them. | Stated on every early-signal result. The data-source seam allows a second source to fill it. | See section 12. This is the largest single limit on "early". |

## 9. Categories

Each category has an explicit rule and a data requirement. All numbers are **default
hypotheses** kept in configuration and versioned (`method_version`).

| Category | Rule (defaults) | Minimum data | Resolution |
|---|---|---|---|
| **Early signals / new** | Created on Roblox ≤ 45 days ago, or first discovered by us ≤ 7 days ago (not counting the database's own first week, when every game was new to it); early signal E > 0; last-24-hour mean ≥ 30; data no older than 48 hours | ≥ 48 hours hourly, ≥ 18 matched hours | Hourly only |
| **Rapid breakout** | G ≥ ln 2; R ≥ 300; acceleration > 0; not a spike | ≥ 14 valid days (acceleration needs them) | Hourly or daily |
| **Sustained growth** | 14-day slope above a threshold; ≥ 9 of 14 up-days; not an update bump or a spike | ≥ 14 valid days | Hourly or daily |
| **Small, high potential** | 30 ≤ R < 300; G > 0; top quartile on engagement proxies (CCU relative to visits, favourites per 1,000 visits, likes %, inferred session length) | ≥ 10 valid days | Hourly or daily |
| **Established** | R ≥ 2,000 and a slope close to zero over 28 days. A benchmark set, not an opportunity | ≥ 28 valid days | Hourly or daily |
| **Declining** | The mirror image of sustained growth: slope below the negative threshold, mostly down-days | ≥ 14 valid days | Hourly or daily |
| **Resurgence** | Created more than 1 year ago; B below half of the vendor's all-time peak, and that peak was recorded at least 30 days ago; G ≥ 0.25 and held ≥ 5 days; not a spike | ≥ 28 valid days | Hourly or daily |

Rules that apply to every category:

- A daily-only game that qualifies is flagged "lower resolution" and never mixed into a
  ranking as if it were hourly.
- **A game with too little data is absent from the category**, not placed at the bottom.
- Every listed game gets an explanation built from its components: the raw numbers, the
  matched share, the resolution and the evidence level of each.
- Every list shows how many games were eligible and how many were tracked.

## 10. Evidence levels

Every number carries a level (ADR 0003). For this method:

| Level | What it covers here |
|---|---|
| `observed` | Hourly and daily CCU buckets, visits, favourites, likes, chart positions, creation and update dates, the vendor's all-time peak. Always with source and `as_of`. |
| `derived` | Daily means, R, B, matched share, G, S, slopes, up-day share, z-scores, acceleration, E, the market index, G_relative. Arithmetic only. |
| `inferred` | Session length (7.8); "former popularity" judged from lifetime visits. |
| `hypothesis` | Every category label, every score and ranking, the "update bump" and "spike" labels, and every threshold and weight. |
| `opinion` | Play notes and AI-drafted commentary (later phases). |

A category is a `hypothesis` even though every input is `observed` or `derived`: the claim
"this is a breakout" is ours, not the data's.

## 11. Validation without look-ahead

A score is only worth having if it beats simple alternatives at predicting something that had
not happened yet when the score was made.

### 11.1 What is tested

- **Outcome:** did the game's daily CCU reach at least 1.5× its level 14 days later?
- **Baselines to beat:** (a) rank by current CCU, (b) rank by naive 7-day percentage change,
  (c) random order.
- **Method versions:** thresholds and weights are versioned. A result always names the
  `method_version` that produced it.

### 11.2 Metrics

- **Precision@20:** of the 20 games ranked highest, the fraction that met the outcome.
  Example: 7 of 20 did, so precision@20 = 0.35. This only means something next to the base
  rate: if 5 % of all tracked games met the outcome, random order would score about 0.05.
- **Spearman correlation:** how well the score's ranking agrees with the ranking by realised
  growth, from −1 to +1. Example with 5 games: score ranks 1, 2, 3, 4, 5 against outcome
  ranks 2, 1, 3, 5, 4. Differences −1, 1, 0, −1, 1; squares sum to 4;
  ρ = 1 − (6 × 4) / (5 × 24) = **0.8**.

### 11.3 Step one: synthetic ground truth

The synthetic world (ADR 0005) plants a known pattern in every fictional game and stores it in
`synthetic_truth`. Detection is checked against that first.

- A label alone is not enough. A planted "breakout" that starts next week has not broken out
  today. The check must compare against the planted **level over time**, not just the name.
- **Passing shows the code implements this document.** It does not show the method works on
  real games. The planted shapes are smooth and the noise is tidy, and the same author wrote
  both the generator and the detector.

### 11.4 Step two: walk-forward on real data

This can start only after about 28 days of our own collection exist (and the first outcomes
arrive 14 days after that). For each evaluation date T:

1. Use series values **as known at T** (`ingested_at ≤ T`), not as corrected later.
2. Use only **games discovered by T** (`first_discovered_at ≤ T`).
3. Compute scores, rank, and freeze the ranking.
4. Read the outcome 14 days later.

**Survivorship bias, and how it is avoided:**

- **Back-filled history is excluded.** When a game is promoted later, we fetch up to 30 days of
  its past in one go. That history was not in our database at T. Using it would mean testing
  only on games we already know became interesting. Rule 1 removes it automatically, because
  those rows were ingested after T.
- **Games that fade out of tracking** have no outcome value. Dropping them flatters the method,
  since fading is itself a failure to grow. Report precision both ways: with those games
  excluded, and with them counted as misses.
- **Tracked games only.** The result describes games this tool was following at T. It says
  nothing about games it never saw.

Two cautions about reading the results:

- Tuning thresholds on a period and then reporting results for the same period is circular.
  Keep a later period untouched for the final check.
- Evaluations on consecutive days share most of their data and their 14-day outcome windows
  overlap. A few weeks of results are a handful of independent observations, not hundreds.

### 11.5 Results on synthetic data (2026-12-04)

`mi validate` runs three checks on a demo database (`analysis/validate.py`). The numbers below
are from two synthetic worlds of 600 fictional games, each with 14 simulated days of
collection, scored at four dates three days apart using only what the database held at each
date. World A (seed 42) is the one the rules were first run on. World B (seed 7, 600 games) was
generated afterwards and nothing was changed after seeing it.

**Check 1: detection.** The same rules are run on the stored data (noise, daily and weekly
rhythm, gaps, a day of lag) and on the planted level with none of that. Precision is the share
of listed games the clean run also lists; recall is the share of the clean run's games found.

| Category | World A precision / recall | World B precision / recall |
|---|---|---|
| Early signals | 1.00 / 0.38 | 1.00 / 0.30 |
| Rapid breakouts | 0.95 / 0.94 | 0.98 / 0.93 |
| Sustained growth | 0.94 / 0.95 | 0.94 / 0.95 |
| Small, high potential | 0.63 / 0.78 | 0.78 / 0.75 |
| Established | 0.98 / 0.90 | 0.98 / 0.91 |
| Declining | 0.98 / 0.89 | 0.98 / 0.91 |
| Resurgence | 0.98 / 0.82 | 1.00 / 0.85 |

Reading it: five categories are stable under noise and gaps. **Early signals miss most of what
the clean run finds** (recall 0.3 to 0.4): a one-day comparison is swamped by hourly noise and
by the weekday effect, exactly the weakness section 5.2 describes. **Small, high potential is
unstable** (precision 0.6 to 0.8): it depends on rank positions within a small group, and a
little noise reorders them.

**Check 2: prediction.** "Was the planted level at least 1.5 times higher 14 days later?"
Precision@20 for five rankings, averaged over the four dates, next to the base rate (what
random order scores):

| World | Base rate | Momentum score | G only | Slope only | Current size | Plain 7-day change |
|---|---|---|---|---|---|---|
| A | 0.25 | 0.30 | 0.20 | 0.31 | 0.40 | 0.16 |
| B | 0.24 | 0.24 | 0.25 | 0.12 | 0.42 | 0.14 |

Spearman correlation with what the level did next: momentum 0.69 (A) and 0.60 (B), plain 7-day
change 0.65 and 0.55, current size −0.11 and 0.01.

Reading it honestly: **the momentum score's top 20 is no better than chance in these worlds**,
and ranking by current size beats it. The score orders the whole field reasonably (Spearman
0.6 to 0.7, a little above the plain 7-day change), but its very top is filled with games
whose jump has already happened. In the generator a finished breakout stops growing and the
largest games are those in long compounding growth, so part of this is the generator's shape,
but that is no reason to trust the ranking. The weights were **not** tuned to fix this: tuning
a score to a generator written by the same author would prove nothing. Until a walk-forward
test on real data exists (11.4), the ranking should be read as "how strongly a game moved
recently", not as a forecast, and the dashboard presents the categories as descriptions of the
recent past.

**Check 3: what landed where.** A table of category against planted pattern. It found one real
bug: Resurgence was listing ordinary breakouts, because a game that is setting its all-time
peak this week is always "well below its peak" a week earlier. The rule now requires the peak
to be at least 30 days old; after that change Resurgence listed only planted resurgences in
both worlds.

**What this does and does not show.** It shows the code implements this document and that
the rules survive the noise and gaps the generator makes. It does not show that any of it
works on real games.

## 12. Limitations and what this cannot tell you

**What the data does not contain. None of these is ever shown as fact:**

- **Revenue or sales.** Player counts are not money.
- **Retention.** We cannot tell 1,000 loyal players from 1,000 different people each hour.
- **Daily active users.** CCU is a snapshot of who is online, not a count of distinct people.
- Demographics, advertising spend, or why players came.
- Anything from before the vendor began tracking.

**What limits "early":**

- **The 14-day hiding.** CCUCheck hides a game for 14 days after finding it. A game is
  typically at least two weeks old before this method can see it at all. "Early signal" means
  early within what the vendor shows, not early in the game's life.
- **The 100-player floor** on the vendor's rising list. Smaller games reach us only through
  charts, search sweeps or a manual watchlist.
- **Freshness.** Each game's hourly history is fetched once a day under the free request
  budget, so "the last 24 hours" can be up to a day old when the signal is computed. (A game
  that has just been promoted to hourly tracking is fetched within the hour.)
- **Capacity.** Only about 120 games can be followed hourly, so early signals are found only
  among games already chosen for close tracking.

**What limits trust in the output:**

- **Thresholds and weights are hypotheses to be tested, not findings.** k = 100, ln 2, 300,
  2,000, "9 of 14", "72 hours" and the rest are starting values chosen by judgment.
- **Categories are labels, not predictions.** "Rapid breakout" describes the recent past.
  Whether it continues is exactly what validation has to measure.
- **Correlation is not cause.** "Update bump" means growth happened near an update.
- **Sampling bias.** Everything is "among tracked games".
- **The vendor can be wrong,** can revise values, and can stop. We inherit its errors.
- **Nothing is validated yet.** Until section 11 has been run on real data, no claim that
  this method finds winners is supported.
- A rising player count says a game is drawing people. It does not say the idea is worth
  copying, that the growth is organic, or that a similar game would do the same.

## 13. Decisions on the points the plan left open

Each point below was undecided in the plan. These are the choices made in Phase 2. All of them
are defaults in `analysis/params.py` and can be changed in `config/settings.toml`.

| # | Open point | Decision | Why |
|---|---|---|---|
| 1 | Rapid breakout needs acceleration, which needs 14 days, but the plan gave the category 10 | The category needs **14 valid days** | A game with less history is covered by Early signals. Shortening acceleration to fit 10 days would make an already noisy number noisier |
| 2 | Declining: 14 or 28 days | **14 days** | It is the mirror image of Sustained growth, so it uses the same window |
| 3 | 14 daily values give only 13 day-to-day changes | Up-days is a **share** of the changes available (default 0.64, which is 9 of 14); at least 8 changes are needed | A share works when a day is missing |
| 4 | No floor on the matched share for R against B | **75 %**: 54 of 72 hour pairs, or 3 of 3 day pairs | Matches the 18-of-24 rule. Below it the means are still stored, but no growth figure is given |
| 5 | "Acceptable gaps" for a provider's daily point | **Any daily point the provider returned is accepted**, and the game is flagged lower resolution with low confidence | The database holds the provider's gap count per fetch, not per day, so a per-day rule cannot be checked. The flag says so instead of pretending |
| 6 | Valid days inside a 14- or 28-day window | At least **78 %**: 11 of 14, 22 of 28, 6 of 7 | About the same tolerance as 18 of 24 hours |
| 7 | Spike definition | Robust z of week-over-week changes; elevated at 3.5; a spike peaked at 6 or more, lasted at most 5 days and has ended (section 7.4) | Week-over-week removes the weekend effect. A still-running jump is "unconfirmed", not a spike |
| 8 | Market index inputs | Top-list snapshots, each paired with the previous day's snapshot at the **same hour of day** (within 90 minutes); games in both; pooled over the day. No pair means no link: the chain breaks and market-relative growth is absent | It is the only stored data covering the whole top list, and it is as-observed (no back-fill bias). Same-hour pairing removes the time-of-day effect |
| 9 | Early-signal details | Size floor is the last-24-hour matched mean (30). "Last 24 hours" end at the game's newest hourly bucket and must be under 48 hours old. Market-relative E subtracts the log of that day's index link, when there is one | A two-day-old series has no three-day R. History is fetched once a day, so the window is tied to the data, not the clock |
| 10 | Combining the engagement proxies | Each proxy becomes a position (0 to 1) within the group of tracked games with 30 ≤ R < 300; the score is the mean of the proxies a game has (at least two); "top quartile" is the best 25 % of the group; with fewer than 8 games in the group there is no list | Positions make different units comparable. A minimum group size stops a "quartile" of two games |
| 11 | Rankings and weights | Each category ranks by its own key (E; G; slope; engagement; size; −slope; G). The general momentum score is `0.5 × G + 0.5 × 7 × slope14`, cut to a quarter for a spike and halved for an update bump | Simple and stated. Section 11.5 shows the score is not yet a useful forecast |
| 12 | Daily means from partly missing days | The plain mean of the hours that exist (18 or more) | Growth itself uses matched hours, so this small bias only reaches the slope and spike tests. Recorded as a known limit |

Two rules were added that the plan did not anticipate:

- **The anchor day** (section 5.4), because yesterday is usually incomplete in the database.
- **The first-week rule for Early signals** (section 9): in a new database every game was
  "first discovered" this week, so discovery only counts after the database's first seven days.

## 14. Gameplay tags, demand per tag, and the journal (Phase 3)

Sections 1 to 13 are about one game at a time. This section is about *kinds* of game, and about
checking the owner's own judgment. Code: `src/marketintel/gameplay/` and `analysis/tags.py`.

### 14.1 Where a tag comes from, and how far to trust it

The vocabulary is `config/taxonomy.toml`: 74 terms in 11 facets (core loop, main actions,
progression, collection, building, exploration, social, onboarding, replayability, theme,
audience). It is a starting vocabulary chosen by judgment, and it is versioned.

| Origin | Evidence level | Confidence | What it really tells you |
|---|---|---|---|
| The provider's genre label | observed | medium | The provider said "Obby & Platformer". That it means *our* term "Obby" is our mapping. Most genre labels are too broad to map at all |
| A word in the game's name | hypothesis | low | "Pet Simulator" says something. "Blade Ball" says nothing, and then no tag is suggested. A name can also lie |
| The owner's play note | opinion | high | First-hand, but one person's view of one session |
| An AI suggestion | opinion | as stated | A guess from the same thin facts, or from what the model believes about the game. **Never applied unless the owner accepts it** |

The owner's decision sits on top and always wins: an accepted term applies even with nothing
suggesting it; a rejected term does not come back by itself.

Keywords match whole words only (a plural "s" is allowed), so "pet" finds "Pets!" and not
"Competition".

### 14.2 Demand per tag

For each tag carried by at least 5 tracked games, every scoring run stores:

```
players        = sum of R over the tag's games
growth         = ln( (sum of R + k) / (sum of B + k) )     over games that have both R and B
growing share  = share of those games with their own G above 0.10
top-3 share    = the three largest games' share of the tag's players
HHI            = sum of (each game's share of the tag's players) squared
```

**In plain English:** add the tag's games together first, then ask how the total moved, how
broad the move was, and how concentrated the players are.

Worked example. A tag has five games. One went from 1,000 to 3,000 players; three were level at
500, 100 and 50; one fell from 200 to 100.

- Sum of B = 1,850; sum of R = 3,750. growth = ln(3,850 / 1,950) = **0.68**, about +97 %.
- Growing share = 1 of 5 = **20 %**. The tag "grew", but only because one game did.
- Top-3 share = (3,000 + 500 + 100) / 3,750 = **96 %**. HHI = 0.80² + 0.13² + 0.03² + 0.03² +
  0.01² ≈ **0.66**: close to a one-game market.

That is why growth is never shown without the other two. Growth needs at least 3 games with a
growth figure; below that it is absent.

**How far to trust it:** every row is a `hypothesis`. Membership of the group rests mostly on
words in names, the group is drawn only from tracked games, and a tag's players can jump
because a game was *tagged*, not because anyone arrived.

### 14.3 The journal

A prediction says a game will **grow**, **hold** or **fall** over 7, 14 or 28 days, with a
reason. It is stamped when written and cannot be backdated.

- **Baseline** = mean of the valid days among the 3 complete days before the call.
  **Outcome** = the same, one horizon later. Whole-week horizons keep both on the same weekdays
  (section 5.1 explains why that matters).
- **grow** if outcome / baseline ≥ 1.2; **fall** if ≤ 0.8; **hold** otherwise.
- If the game has no data 3 days after the due date, the prediction is **unresolvable**. It is
  counted separately and never dropped: a game fading out of tracking is itself an outcome.
- Each prediction stores what the method's momentum score said at that moment (above +0.10 is
  read as "grow", below −0.10 as "fall"). Later, the owner's hit rate and the method's can be
  compared on the very same calls.

A few checked calls prove nothing. With three possible answers, guessing gets about a third
right, and the gap between a third and a half needs dozens of calls to show.

### 14.4 What was and was not verified

Verified on synthetic data: keyword matching, the decision rules, the demand arithmetic, the
journal's checking against simulated time, and the pack round trip.

Not verified, and not verifiable on the demo:

- **Whether name keywords tag real games well.** The demo's fictional names are built from the
  very words the keywords look for, so matching them shows the code works and nothing more.
- **Whether demand per tag means anything.** The demo plants patterns per game, not per kind of
  game, so differences between tags in the demo are noise.
- **Whether AI suggestions are any good.** The only responses imported so far were hand-written
  test files.

## 15. Reading an idea's evidence (Phase 4)

Phase 4 adds no new measurement. An idea's evidence pack is a selection of numbers defined in
sections 7, 9 and 14, gathered around the idea's tags. This section says how to read it.

### 15.1 What each part is, and how firm

| Part | What it is | Evidence |
|---|---|---|
| The pitch, notes and verdict | The owner's own words | opinion |
| "Tracked games" per tag | Games whose *effective* tags (14.1) include the term | hypothesis: most tags are name guesses |
| "Their players" per tag | Sum of those games' sizes, for the games whose size is known | derived from a hypothesis |
| Share, growth, clearly growing, top 3 hold | The tag's stored demand row (14.2), unchanged | hypothesis |
| The ladder | Games sharing at least *n* of the idea's tags | hypothesis |
| A closest game's players and growth | Its scored values (7.1), or one reading when unscored | derived, or observed for one reading |
| A shared tag on a closest game | Marked as a name guess, the provider's label, or confirmed by the owner | as marked |

### 15.2 Three ways to misread it

- **An empty ladder top is not an open niche.** "No tracked game carries all the tags" is also
  what sparse or wrong tags look like. The pack says so in its gaps.
- **A big "their players" figure can be one game.** Read it with "top 3 hold": a tag whose three
  biggest games hold most of its players is a few hits, not broad demand.
- **A tag's growth is about its summed players** (14.2), so one large game can carry it. "Clearly
  growing" shows how many of its games rose themselves.

### 15.3 What was and was not verified

Verified on synthetic data: that the pack's counts match the tags, that its demand rows are the
stored ones, that unknown values stay unknown, and that a saved report does not change.

Not verified: whether the evidence helps make better decisions. Only the owner's journal and
saved verdicts, read back months later, can show that.

## 16. Player counts that may not be players

**In plain English:** the player count says how many clients are connected, not how many
people are playing. Some games run automated accounts ("bots") to look popular, and in others
real players leave an idle character running. Taken at face value, one such game can make its
whole tag look in demand. The method now flags counts that look unusual, and tag demand is
stored both ways.

### 16.1 The four signs

| Sign | Rule (defaults; all are hypotheses) | Needs | Evidence level |
|---|---|---|---|
| **Flat day** | On the typical (median) full day of the last 7, the quietest hour holds at least 80 % of the busiest | 3 full days (22 of 24 hourly buckets each) | hypothesis |
| **Long sessions** | Inferred session length (7.8) is at least 90 minutes | A valid day, and two visit counts 20 hours apart | hypothesis |
| **Few favourites** | Favourites per 1,000 visits under a tenth of the median tracked game | 100,000 visits; 20 games to compare with | hypothesis, supporting only |
| **Few votes** | Likes plus dislikes per 1,000 visits under a tenth of the median tracked game | The same | hypothesis, supporting only |

- **Flat day, worked example.** A game with 40,000 players at its quietest hour and 80,000 at
  its busiest has a ratio of 0.5: normal. One with 480,000 and 500,000 has 0.96: flat. The single
  most extreme hour at each end is left out first, so one odd reading (a restart, a missed
  sample) decides nothing. A day with fewer than 22 hours is not judged, because the missing
  hours could be exactly the quiet ones.
- **Long sessions, worked example.** 500,000 connected players and 5,000,000 visits a day give
  500,000 x 1,440 / 5,000,000 = 144 minutes per visit.
- **The label.** A game with a flat day or long sessions gets the label
  `unusual_count`. Few favourites or few votes alone does not raise it (an unloved game shows
  either); the two together do. Games under 100 players are not checked.

### 16.2 What the label does

- It is shown on the game wherever the game is listed, and a listed game's explanation says so.
- **Rankings are not changed.** A flagged game keeps its place in a category list; the reader
  sees the label. Removing it silently would hide exactly the games worth a second look.
- **Tag demand is stored both ways** (`tag_demand.players` and `players_trusted`, `growth` and
  `growth_trusted`, plus `set_aside_games`). The first figures count every tagged game, as
  before.
- **The owner's mark wins.** `mi count distrust <game>` sets a game aside whether or not it is
  flagged; `mi count trust <game>` keeps a flagged game in. A game is *set aside* when the owner
  distrusts it, or when it is flagged and the owner has not said to trust it. Totals follow at
  the next scoring run.

### 16.3 What this cannot do

- **It cannot tell bots from idle players.** A game where real people farm overnight with an
  idle character shows the same flat curve and the same long sessions. The label says the count
  *looks unusual*. It never says a game is botted.
- **It misses bots that rejoin.** Each rejoin adds a visit, so sessions look short; and a farm
  that follows a day-and-night schedule is not flat.
- **It misses a padded game with a large real audience** when the real visits keep the inferred
  session under the threshold and the real rhythm keeps the day from being flat.
- **The market index is not corrected.** It sums the top list, so a large farm switching on or
  off still moves it (7.7).
- **Concentration figures** (top-3 share, HHI) still count every game.

### 16.4 Where the thresholds came from

All of them are starting values chosen by judgment: 80 % for a flat day, 90 minutes for a long
session (several times a typical session of a quarter of an hour), and a tenth of the typical
game for favourites and votes. **Not validated.** The demo data has no planted bot pattern, so
`mi validate` says nothing about this rule; the tests use hand-made series.

