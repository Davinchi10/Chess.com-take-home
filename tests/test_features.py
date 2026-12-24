"""Leakage checks for the features. Run after src/features.py."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.tree import DecisionTreeClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from evaluate import accuracy, log_loss  # noqa: E402
from features import EXPECTATION_END, FEATURES, build, expected_curve, with_ratings  # noqa: E402
from split import TEST_START, load_test, load_train, rolling_folds  # noqa: E402

DATA = ROOT / "data" / "processed"
POINTS = {"win": 1.0, "draw": 0.5, "loss": 0.0}
# After EXPECTATION_END: middle of an event, first predicted round, and last round.
CUTS = [("2026-05-12", 6), ("2026-08-04", 2), ("2026-11-10", 11)]


@pytest.fixture(scope="module")
def games():
    return pd.read_csv(DATA / "all_games.csv.gz")


@pytest.fixture(scope="module")
def built(games):
    return build(games)


@pytest.fixture(scope="module")
def saved():
    return pd.read_csv(DATA / "features.csv.gz")


def sabotage(features):
    """Deliberate leak: add the game's own result to the hot-hand features."""
    points = features["result"].map(POINTS)
    out = features.assign(white_hot=features["white_hot"] + points,
                          black_hot=features["black_hot"] + 1 - points)
    return out.assign(hot_diff=out["white_hot"] - out["black_hot"])


def split_at(games, cut):
    """Masks for (this round or later, strictly after this round)."""
    date, rnd = cut
    same = games["event_date"] == date
    later = games["event_date"] > date
    return later | (same & (games["round"] >= rnd)), later | (same & (games["round"] > rnd))


def rewrite(games, mask):
    out = games.copy()
    out.loc[mask, "result"] = out.loc[mask, "result"].map(
        {"win": "loss", "loss": "win", "draw": "win"})
    for col in ("white_post_elo", "black_post_elo"):
        out.loc[mask, col] += 500
    return out


def moved(a, b, urls):
    """Features that differ between two builds for the given games."""
    a, b = (x.set_index("url").loc[urls, FEATURES] for x in (a, b))
    return [f for f in FEATURES if not np.allclose(a[f], b[f], equal_nan=True)]


# 1. Rewrite the future
@pytest.mark.parametrize("cut", CUTS)
def test_rewriting_the_future_changes_nothing(games, built, cut):
    from_here, after = split_at(games, cut)
    rebuilt = build(rewrite(games, from_here))
    assert moved(built, rebuilt, games.loc[~after, "url"]) == []
    # Later features must react, or this test would prove nothing.
    assert {"hot_diff", "form_diff", "white_vs_first", "white_vs_third"} <= set(
        moved(built, rebuilt, games.loc[after, "url"]))


# 2. Delete the future
@pytest.mark.parametrize("cut", CUTS)
def test_deleting_the_future_changes_nothing(games, built, cut):
    from_here, after = split_at(games, cut)
    rebuilt = build(rewrite(games, from_here)[~after])
    assert moved(built, rebuilt, games.loc[~after, "url"]) == []


# 3. Round timing
def test_each_round_starts_after_the_previous_one_has_finished(games):
    start = (pd.to_datetime(games["start_time"]) - pd.Timestamp(0)).dt.total_seconds()
    rounds = games.assign(start=start).groupby(["event_date", "round"]).agg(
        start=("start", "min"), end=("end_time", "max"))
    previous_end = rounds.groupby("event_date")["end"].shift()
    late = rounds[previous_end > rounds["start"]]
    assert late.empty, late


# 4. Independent recount
def recount(games, g, edge, slope):
    """Recalculate one game's features from the raw history, one player at a time."""
    def expected(own_elo, opponent_elo, is_white):
        logit = np.where(is_white, edge, -edge) + slope * (own_elo - opponent_elo) / 400
        return 1 / (1 + np.exp(-logit))

    today = games[(games["event_date"] == g.event_date) & (games["round"] < g.round)]
    earlier = games[(games["event_date"] < g.event_date) & ~games["no_show"]]
    points = today["result"].map(POINTS)
    totals = pd.concat([points.groupby(today["white"]).sum(),
                        (1 - points).groupby(today["black"]).sum()]).groupby(level=0).sum()
    out = {}
    for side in ("white", "black"):
        p, elo_now = getattr(g, side), getattr(g, f"{side}_pre_elo")

        def own_games(frame):
            own = frame[(frame["white"] == p) | (frame["black"] == p)]
            own = own.sort_values(["event_date", "round"])
            is_white = own["white"] == p
            got = own["result"].map(POINTS)
            return (got.where(is_white, 1 - got),
                    own["white_elo"].where(is_white, own["black_elo"]),
                    own["black_elo"].where(is_white, own["white_elo"]), is_white)

        got, own_elo, opponent, is_white = own_games(today[~today["no_show"]])
        out[f"{side}_hot"] = (got - expected(own_elo, opponent, is_white)).sum()
        got, _, opponent, is_white = (x.tail(33) for x in own_games(earlier))
        out[f"{side}_form"] = (got - expected(elo_now, opponent, is_white)).sum() / (len(got) + 10)
        others = totals.drop(p, errors="ignore").sort_values(ascending=False)
        out[f"{side}_vs_first"] = totals.get(p, 0.0) - others.iloc[0]
        out[f"{side}_vs_third"] = totals.get(p, 0.0) - others.iloc[2]
    for name in ("hot", "form"):
        out[f"{name}_diff"] = out[f"white_{name}"] - out[f"black_{name}"]
    out["elo_diff"] = g.white_pre_elo - g.black_pre_elo
    out["avg_elo"] = (g.white_pre_elo + g.black_pre_elo) / 2
    return out


def recount_mismatches(games, features):
    games = with_ratings(games)
    curve = expected_curve(games)
    sample = features.sample(150, random_state=0).set_index("url")
    wrong = set()
    for g in games[games["url"].isin(sample.index)].itertuples():
        values = recount(games, g, *curve)
        assert set(values) == set(FEATURES)
        wrong |= {f for f, v in values.items() if abs(v - sample.loc[g.url, f]) > 1e-4}
    return wrong


def test_independent_recount_matches(games, saved):
    assert recount_mismatches(games, saved) == set()


# 5. Random results
def score_on_coin_flips(features):
    """Train and score on coin-flip results; anything above 50% is a leak."""
    train = features[(features["event_date"] < TEST_START) & (features["round"] >= 2)
                     & features["elo_diff"].notna()]
    *_, (fit, val) = rolling_folds(train)
    model = HistGradientBoostingClassifier(max_iter=100, random_state=0)
    model.fit(fit[FEATURES], fit["result"])
    return (model.predict(val[FEATURES]) == val["result"]).mean()


@pytest.fixture(scope="module")
def coin_flips(games):
    flips = np.random.default_rng(0).choice(["win", "loss"], len(games))
    return build(games.assign(result=flips))


def test_random_results_cannot_be_predicted(coin_flips):
    assert abs(score_on_coin_flips(coin_flips) - 0.5) < 0.02


# 6. Too good to be true
def single_feature_scores(features):
    train = features[features["event_date"] < TEST_START]
    *_, (fit, val) = rolling_folds(train)
    scores = {}
    for f in FEATURES:
        tree = DecisionTreeClassifier(max_leaf_nodes=32, min_samples_leaf=200, random_state=0)
        tree.fit(fit[[f]], fit["result"])
        p = tree.predict_proba(val[[f]])
        scores[f] = (log_loss(val["result"], p), accuracy(val["result"], p))
    return pd.DataFrame(scores, index=["log_loss", "accuracy"]).T.sort_values("log_loss")


def test_no_single_feature_beats_elo(saved):
    scores = single_feature_scores(saved)
    print(scores.round(4).to_string())
    assert scores.index[0] == "elo_diff"


# 7. Split boundaries
def test_split_boundaries(saved):
    train, test = load_train(DATA / "features.csv.gz"), load_test(DATA / "features.csv.gz")
    assert len(train) + len(test) == len(saved)
    assert not set(train["event"]) & set(test["event"])
    assert train["event_date"].max() < test["event_date"].min()
    folds = list(rolling_folds(train))
    assert len(folds) == 4
    for fit, val in folds:
        assert fit["event_date"].max() < val["event_date"].min()
    # The expected-score curve never sees validation or test games.
    assert EXPECTATION_END <= folds[0][1]["event_date"].min()


# 8. Sabotage: with a deliberate leak, tests 1, 4, 5 and 6 must all notice
def test_sabotage_is_caught(games, built, saved, coin_flips):
    from_here, after = split_at(games, CUTS[0])
    rebuilt = build(rewrite(games, from_here))
    assert "white_hot" in moved(sabotage(built), sabotage(rebuilt), games.loc[~after, "url"])
    assert "white_hot" in recount_mismatches(games, sabotage(saved))
    assert score_on_coin_flips(sabotage(coin_flips)) > 0.52
    assert single_feature_scores(sabotage(saved)).index[0] == "hot_diff"
