"""Time-based split shared by every model. Events are never divided between sets.

Train: Sep 2, 2025 to Sep 22, 2026 (54 events, about 80% of games)
Test:  Sep 29 to Dec 22, 2026 (12 events, about 20%), scored once at the very end
"""
from pathlib import Path

import pandas as pd

GAMES = Path(__file__).resolve().parents[1] / "data" / "processed" / "games.csv.gz"
TEST_START = "2026-09-29"
N_FOLDS = 4
EVENTS_PER_FOLD = 6


def load_train(path=GAMES):
    games = pd.read_csv(path)
    return games[games["event_date"] < TEST_START].reset_index(drop=True)


def load_test(path=GAMES):
    games = pd.read_csv(path)
    return games[games["event_date"] >= TEST_START].reset_index(drop=True)


def rolling_folds(train):
    """Yield (fit, validate) frames: fit on the past, validate on the next events."""
    dates = sorted(train["event_date"].unique())
    first = len(dates) - N_FOLDS * EVENTS_PER_FOLD
    for i in range(N_FOLDS):
        cut = first + i * EVENTS_PER_FOLD
        fit, val = dates[:cut], dates[cut:cut + EVENTS_PER_FOLD]
        yield train[train["event_date"].isin(fit)], train[train["event_date"].isin(val)]
