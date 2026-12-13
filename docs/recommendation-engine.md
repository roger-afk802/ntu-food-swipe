# Recommendation Engine

## Problem

A good lunch suggestion must satisfy hard constraints, reflect what this user likes, and not show the
same ten restaurants every time. The data is incomplete: many small shops have no listed price or
opening hours. The course also required that recommendations be **explainable**, and the team chose
not to use machine learning or language models for ranking.

## Design decisions

| Decision | Reason |
|---|---|
| Three separate stages: filter → score → select | Each stage has one responsibility and can be tested with fixed inputs |
| Hard filters never relax to fill a deck | A short, correct deck is better than recommending a closed restaurant or one too far away |
| Unknown is not a match | Unknown opening hours or prices keep the restaurant with an explicit warning instead of assuming it fits |
| Additive rule-based score with named constants | Every number on a card can be traced to one rule; weights live in one place |
| Randomness only in selection, through an injectable `random.Random` | Results are reproducible in tests and the global random state is never touched |
| Diversity is handled in selection, not in the score | The displayed score and reasons stay faithful to the user's preferences |

## Implementation

```mermaid
flowchart LR
    C[(Catalog)] --> F
    subgraph F[1 · Hard filters · services/filtering.py]
        F1[collection · meal period · dietary] --> F2[open now · budget]
        F2 --> F3[walking distance batch] --> F4[open at arrival]
    end
    F --> S[2 · Score<br>services/scoring.py]
    H[(User history)] --> S
    S --> SEL[3 · Select<br>services/selection.py]
    E[(Session exposures)] --> SEL
    SEL --> D["Deck: 6 ranked + up to 4 exploration"]
```

### 1. Hard filters

The filters apply in a fixed order:

1. Collection, meal period and dietary requirements.
2. Opening status now, and budget.
3. One batched walking-distance estimate for all survivors.
4. Opening status at the estimated arrival time, in Asia/Taipei.

Warning codes keep uncertainty visible:

| Warning | Meaning |
|---|---|
| `open_status_unknown` | No usable opening hours |
| `arrival_open_status_unknown` | Arrival time falls outside known hours data |
| `budget_fit_unknown` | Price unknown or not confirmed within budget |
| `budget_fit_possible` | Price range overlaps the budget but is not fully inside it |
| `meal_period_unknown` | Meal period inferred or missing |

The frontend shows every warning on the card in plain language.

### 2. Personal score

`S = P + W + R + M`, computed in [`services/scoring.py`](../services/scoring.py):

| Component | Rule | Bound |
|---|---|---|
| **P** preference | +20 once if the restaurant shares a preferred cuisine | 0 or 20 |
| **W** swipe history | +3 per right swipe and −1 per left swipe on restaurants of the same cuisine | −15 … +15 |
| **R** own rating | 10 × (average rating of *this* restaurant − 3) | −20 … +20 |
| **M** recent visit | −30 × max(0, 1 − days since last visit / 7) | −30 … 0 |

- Swipe history is looked up against the **full** catalog, so a swipe on a restaurant that is filtered
  out today still informs cuisine taste.
- Records after the caller-provided `now` are ignored, and inputs are never mutated.
- Each nonzero component adds a reason code. The card turns it into text such as
  「曾右滑同類料理」 ("you liked similar cuisine").

Distance, price and data completeness do **not** affect the score: they are filters, not preferences.

### 3. Selection

[`services/selection.py`](../services/selection.py) builds a 10-card deck:

1. Shuffle a copy of the candidates, then stable-sort by descending ranking score, so equal scores
   appear in random order.
2. Ranking score = personal score − 2 × times already shown this session − 15 if the restaurant is a
   major chain.
3. When the client sends last-seen rounds, restaurants not yet seen this session come first, then
   earlier exposures from oldest to newest.
4. Take the top **6** as ranked cards and sample up to **4 exploration** cards uniformly from the rest.
   Exploration cards carry `random_exploration` and are placed last.
5. Allow at most **one major chain** per deck (McDonald's, Starbucks and others, matched by brand
   aliases). Favorites and the user's own collections are exempt, and chains may fill a deck that
   would otherwise be short.

Exposure counts are kept per browser tab, account and filter combination in `sessionStorage`, and
are sent with each request. The server stores none of them.

## Validation

- Unit tests fix `now`, the user, the catalog and the seed, then assert exact decks, scores, reasons
  and warnings (`tests/test_scoring.py`, `tests/test_selection.py`, `tests/test_recommender.py`).
- Property-style checks cover the following:
  - no duplicate IDs;
  - hard filters still hold in exploration slots;
  - an empty candidate list still validates user IDs and timestamps;
  - the global random state is untouched.
- An offline diversity experiment compared five
  strategies, A–E, over 10 consecutive rounds. It used real catalog snapshots, three origins and five
  meal times for the pool analysis, and three user profiles at lunch and dinner for the repeat analysis.

## Results

**Exposure penalty (v0.5.1).** Setup: 8+2 decks, lunch and dinner pools of 50 and 53 restaurants,
three user profiles, seeds 42–51. Averages are over the six profile × meal combinations; score
retention is over the four profiles with a preference signal.

| Strategy | Adjacent-round repeat rate | 10-round pool coverage | Personal score retained | P50 latency |
|---|---:|---:|---:|---:|
| A · baseline 8+2 | 49.6% | 73.7% | 100% | 4.37 ms |
| C · hard session de-duplication | 23.3% | 100% | 55.8% | 4.36 ms |
| **E · exposure penalty λ = 2 (adopted)** | **33.9%** | **90.1%** | **93.0%** | 4.36 ms |

λ = 2 was the only tested setting that kept the average personal score at or above 8.0 and brought the
repeat rate below 35%. Hard de-duplication (C) repeated less, but lost almost half of the
personalization.

**6 + 4 with unseen-first ordering (v0.6.0).** With the expanded 754-restaurant catalog, the deck
changed to 6 ranked + 4 exploration cards with unseen-first ordering. A fixed five-round check on the
real catalog with the walking network returned **50 unique restaurants with 0% adjacent-round
overlap**. That check is a separate, smaller test from the table above.

## Limitations

- The score uses cuisine labels only. Restaurants with sparse or generic labels gain little from
  preferences.
- Swipe scores do not decay over time, and repeated identical swipe events are counted each time.
- Exposure tracking is per tab. A new tab starts a fresh session by design.
- Breakfast and late-night pools are small (sometimes under 10 restaurants), because few restaurants
  have verified opening hours for those periods.
