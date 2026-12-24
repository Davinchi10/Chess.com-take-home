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
from build_games import is_no_show  # noqa: E402
from evaluate import accuracy, log_loss  # noqa: E402
from features import EXPECTATION_END, FEATURES, H2H_PRIOR, build, expected_score  # noqa: E402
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
    """Deliberate leak: add the game's own result to the score."""
    points = features["result"].map(POINTS)
    return features.assign(white_score=features["white_score"] + points,
                           black_score=features["black_score"] + 1 - points)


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
    assert {"score_diff", "streak_diff", "hot_diff", "white_vs_first", "h2h_residual"} <= set(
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
def recount(games, g):
    """Recalculate one game's features from the raw history, one player at a time."""
    history = games[(games["event_date"] < g.event_date)
                    | ((games["event_date"] == g.event_date) & (games["round"] < g.round))]
    event = history[history["event_date"] == g.event_date]
    points = event["result"].map(POINTS)
    totals = pd.concat([points.groupby(event["white"]).sum(),
                        (1 - points).groupby(event["black"]).sum()]).groupby(level=0).sum()
    out = {}
    for side in ("white", "black"):
        p = getattr(g, side)
        own = event[((event["white"] == p) | (event["black"] == p)) & ~event["no_show"]]
        is_white = own["white"] == p
        got = own["result"].map(POINTS).where(is_white, 1 - own["result"].map(POINTS))
        expected = own["expected"].where(is_white, 1 - own["expected"])
        run = 0
        for x in got[::-1]:
            if x == 0.5 or (run and (x == 1) != (run > 0)):
                break
            run += 1 if x == 1 else -1
        others = totals.drop(p, errors="ignore").sort_values(ascending=False)
        out[f"{side}_score"] = totals.get(p, 0.0)
        out[f"{side}_streak"] = run
        out[f"{side}_hot"] = (got - expected).sum()
        out[f"{side}_vs_first"] = out[f"{side}_score"] - others.iloc[0]
        out[f"{side}_vs_third"] = out[f"{side}_score"] - others.iloc[2]
    for name in ("score", "streak", "hot"):
        out[f"{name}_diff"] = out[f"white_{name}"] - out[f"black_{name}"]
    met = history[~history["no_show"] & (
        ((history["white"] == g.white) & (history["black"] == g.black))
        | ((history["white"] == g.black) & (history["black"] == g.white)))]
    residual = met["result"].map(POINTS) - met["expected"]
    out["h2h_games"] = len(met)
    out["h2h_residual"] = residual.where(met["white"] == g.white, -residual).sum() / (
        len(met) + H2H_PRIOR)
    out["elo_diff"] = g.white_pre_elo - g.black_pre_elo
    out["avg_elo"] = (g.white_pre_elo + g.black_pre_elo) / 2
    out["round"] = g.round
    late = g.round >= 10
    out["leader_late"] = int(late and max(out["white_vs_first"], out["black_vs_first"]) > 0)
    out["chaser_late"] = int(late and any(
        -1 <= out[f"{s}_vs_third"] <= -0.5 for s in ("white", "black")))
    return out


def recount_mismatches(games, features):
    games = games.assign(no_show=is_no_show(games))
    games["expected"] = expected_score(games)
    late = features[features["round"] >= 10]
    pools = [features.sample(100, random_state=0),
             late[late["leader_late"] == 1].sample(20, random_state=0),
             features[features["h2h_games"] >= 2].sample(30, random_state=0)]
    sample = pd.concat(pools).drop_duplicates("url").set_index("url")
    rows = games[games["url"].isin(sample.index)]
    wrong = set()
    for g in rows.itertuples():
        for name, value in recount(games, g).items():
            if abs(value - sample.loc[g.url, name]) > 1e-4:
                wrong.add(name)
    return wrong


def test_recount_covers_every_feature_and_matches(games, saved):
    g = next(games[games["round"] == 5].assign(no_show=False, expected=0.5).itertuples())
    assert set(recount(games.assign(no_show=False, expected=0.5), g)) == set(FEATURES)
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
    assert "white_score" in moved(sabotage(built), sabotage(rebuilt), games.loc[~after, "url"])
    assert "white_score" in recount_mismatches(games, sabotage(saved))
    assert score_on_coin_flips(sabotage(coin_flips)) > 0.52
    leaked = sabotage(saved)
    leaked["score_diff"] = leaked["white_score"] - leaked["black_score"]
    assert single_feature_scores(leaked).index[0] == "score_diff"
