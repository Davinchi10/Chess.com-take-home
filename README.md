# Predicting Titled Tuesday results before the game starts

Chess.com take-home, **Option A**: predict whether White wins, draws or loses, using only information available before the game.

**Result:** on 12 unseen tournaments (21,703 games), the final logistic regression has a log loss of **0.802**, against 0.807 for a model that only knows the Elo difference and 0.931 for always predicting the average rates. It picks the right result **67.5%** of the time, the same as Elo alone. The extra features make the probabilities better, but don't pick more winners.

## Run it

You need Python 3.11 or newer.

```bash
./run.sh
```

This installs the dependencies in `.venv`, builds the features, runs the leakage tests, compares the models and scores the test set. It takes about 2 to 3 minutes and uses the processed games included in this repo.

To collect the games from the Chess.com API again first, which adds a few minutes:

```bash
./run.sh --download
```

On a Mac, if LightGBM fails to load, run `brew install libomp`.

## Results

Test set: Sep 29 to Dec 22, 2026. Lower log loss is better.

| Model | Log loss | Accuracy | Beats Elo-only baseline in |
|---|---|---|---|
| Average win/draw/loss rates | 0.9307 | 48.1% | |
| Baseline: logistic regression on Elo difference | 0.8070 | 67.5% | |
| **Final model: logistic regression, 12 features** | **0.8024** | 67.5% | 12 of 12 events |
| LightGBM, same 12 features | 0.8004 | 67.5% | 11 of 12 events |

**Why the final model isn't the one with the best test score:** in validation, the two models were nearly tied (0.8132 and 0.8125), and LightGBM was ahead in only 13 of 24 events. I had decided that a near-tie would go to the simpler model, so I fixed that choice before scoring the test set. LightGBM then did better on the test set, in 11 of 12 events. I kept the original choice, because switching would mean choosing a model with the test set.

## Data

- **Source:** all 66 Titled Tuesdays I could find from Sep 2, 2025 to Dec 22, 2026, with 125,673 games. Titled Tuesday changed from 3+1 to 5+0 on Sep 2, 2025, so every game has the same time control.
- **Pre-game Elo:** the API only gives each player's rating *after* the game. I use the rating from the player's previous game in the same event instead.
- **Games predicted:** 108,132, from round 2 onward. I left out:
  - round 1 and late joiners' first games (no earlier game in the event to take a rating from)
  - 2,023 no-shows: games lost on time by move 2, or resigned before anyone moved

## Decisions and trade-offs

### Data split

- **80/20 by date, never splitting an event:** 54 events for training and the latest 12 for testing. A random split would let the model learn from games played after the ones it's tested on.
- **Rolling validation inside the 80%:** four folds, each training on the past and validating on the next six events. All feature and model choices were made there. The test set was scored after those choices were fixed.

### Features

The model uses **12 features** in four groups: 2 rating + 3 form + 3 hot hand + 4 standings.

| # | Feature | What it is |
|---|---|---|
| | **Rating (2)** | *Elo difference does most of the work. Stronger players draw more.* |
| 1 | `elo_diff` | White's pre-game Elo minus Black's |
| 2 | `avg_elo` | Average pre-game Elo of the two players |
| | **Form (3)** | *Last 33 games in earlier events, compared with what the player's current Elo predicts* |
| 3 | `white_form` | White's form |
| 4 | `black_form` | Black's form |
| 5 | `form_diff` | White's form minus Black's |
| | **Hot hand (3)** | *Points above expectation so far today. Tests whether being "on a roll" matters.* |
| 6 | `white_hot` | White's points above expectation |
| 7 | `black_hot` | Black's points above expectation |
| 8 | `hot_diff` | White's minus Black's |
| | **Standings (4)** | *Players may take more or less risk depending on their position* |
| 9 | `white_vs_first` | White's points ahead of or behind 1st place |
| 10 | `black_vs_first` | Black's points ahead of or behind 1st place |
| 11 | `white_vs_third` | White's points ahead of or behind 3rd place |
| 12 | `black_vs_third` | Black's points ahead of or behind 3rd place |

**Elo difference provides about 96% of the model's improvement over guessing.** The other 11 features together add the remaining 4%. This is measured by log loss on the test set, where guessing means always predicting the average win, draw and loss rates.

**Form is the most useful feature after Elo.** My first version compared old games with the ratings at the time. Judging them against the player's current rating instead tripled its benefit, because it stops counting improvement that the rating already reflects.

**Tried and dropped:** round, score, win/loss streak, head-to-head, number of past games, late-round flags for leaders and chasers, and late local time estimated from country flags. Sole leaders did draw far more often in the last two rounds (35%, against 13% expected), but that was only 63 games.

### Preventing leaks

28 automated tests check that nothing from during or after a game reaches its features. For example, they:
- rewrite or delete all future results and confirm the features don't change
- recalculate the features with separate code
- replace all results with coin flips and confirm they can't be predicted
- add leaks on purpose and confirm the tests catch them

I also compared a sample of 2,340 pre-game ratings with players' own game histories: 99.9% matched.

## How good is it, honestly?

- **It picks almost exactly the same results as Elo alone.** The final model and the baseline chose the same most likely result in **99.5%** of test games (all but 106 of 21,703). Their probabilities for each outcome differ by **2.2 percentage points** on average, which is rarely enough to change the favorite.
- **The gain over Elo is real but small.** It appears in all 12 test events, but it's only a 0.6% lower log loss. Elo already sums up most of what can be known before a game.
- **The probabilities can be trusted.** Among the fifth of test games where the model was most confident in White, it predicted a 77.8% win rate and White won 78.2%.

Overall, the main model's extra features barely move the needle. The improvement is measurable across thousands of games, but in practice its probabilities would likely be indistinguishable from those based on Elo difference alone.

## With more time

1. **Draw tendency:** how often each player draws compared with what's expected. Nothing in the model describes playing style yet.
2. **Games outside Titled Tuesday:** each player's full blitz history would give more accurate ratings and form, and make round 1 usable.
3. **More LightGBM tuning:** the smallest trees I tried (7 leaves) worked best, so even smaller ones may do better. This would need new events for a fair test.

## Time spent

About **2 hours 15 minutes** in total:

| Part | Time |
|---|---|
| Understanding the task and planning | 7 min |
| Collecting and cleaning data, pre-game Elo, rating leak tests | 27 min |
| Data split and baseline | 8 min |
| First features and leak tests | 17 min |
| Training both models | 3 min |
| Refining features, more leak tests | 27 min |
| Final test and model choice | 9 min |
| One-command script and README | 35 min |

The total comes from the session log. The split between parts is an estimate.

## AI usage

I built this with Claude Code, which wrote the code and ran the experiments. I directed the work and made the main decisions, including the date range, the split, the no-show rule, the models and the final feature set. The full session is in [transcript.md](transcript.md).

## Project structure

| File | What it does |
|---|---|
| `run.sh` | Runs everything |
| `src/collect.py` | Downloads the games, one request at a time, and saves them so it can resume |
| `src/build_games.py` | Calculates pre-game Elo and removes no-shows |
| `src/features.py` | Builds the 12 features |
| `src/split.py`, `src/evaluate.py` | The data split and metrics shared by every model |
| `src/baseline.py` | The Elo-only baseline on its own |
| `src/models.py` | Compares the models by rolling validation |
| `src/importance.py` | Measures how much each feature matters |
| `src/final_test.py` | Scores the test set |
| `tests/` | The leakage tests |
| `data/processed/` | The processed games and features |
| `reports/` | Validation, test and feature importance scores |
| `transcript.md` | The AI agent transcript |
