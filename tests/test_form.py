"""Leakage checks aimed at the form feature. Run after src/features.py."""
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import features  # noqa: E402
from features import FEATURES, FORM_GAMES, FORM_PRIOR, POINTS, build  # noqa: E402
from features import expected_curve, with_ratings  # noqa: E402
from importance import event_losses  # noqa: E402
from split import TEST_START, load_train  # noqa: E402

DATA = ROOT / "data" / "processed"
FORM = ["white_form", "black_form", "form_diff"]
OTHERS = [f for f in FEATURES if f not in FORM]
EVENT = "2026-08-11"


@pytest.fixture(scope="module")
def games():
    return pd.read_csv(DATA / "all_games.csv.gz")


@pytest.fixture(scope="module")
def saved():
    return pd.read_csv(DATA / "features.csv.gz")


def leak_post_elo(games):
    """Sabotage: build with post-game ratings in place of pre-game ones."""
    return build(games.assign(white_pre_elo=games["white_post_elo"],
                              black_pre_elo=games["black_post_elo"]))


def leak_today(games):
    """Sabotage: treat every round as its own event, so earlier rounds today count."""
    day = games["event_date"] + "-" + games["round"].astype(str).str.zfill(2)
    return build(games.assign(event_date=day))


# 1. Only past events
def games_using_today(games, builder, monkeypatch):
    """Count games whose form uses anything that ended after the event began.

    Ratings are replaced by end times, so the opponent ratings stored in a player's
    history show exactly when each past game ended.
    """
    end = games["end_time"].astype(float)
    timed = games.assign(white_pre_elo=end, black_pre_elo=end)
    with monkeypatch.context() as m:
        m.setattr(features, "form",
                  lambda history, *_: max((h[1] for h in history), default=0.0))
        newest = builder(timed).set_index("url")[["white_form", "black_form"]].max(axis=1)
    start = (pd.to_datetime(games["start_time"]) - pd.Timestamp(0)).dt.total_seconds()
    event_start = start.groupby(games["event_date"]).transform("min")
    return int((newest.loc[games["url"]].to_numpy() >= event_start.to_numpy()).sum())


def test_form_uses_only_games_from_before_the_event(games, monkeypatch):
    assert games_using_today(games, build, monkeypatch) == 0


def form_moved(games, changed, builder, urls):
    a, b = (builder(g).set_index("url").loc[urls, FORM] for g in (games, changed))
    return not np.allclose(a, b, equal_nan=True)


# 2. Same-event rewrite
def same_event_rewrite(games):
    games = games[games["event_date"] <= EVENT]
    today = games["event_date"] == EVENT
    changed = games.copy()
    changed.loc[today, "result"] = changed.loc[today, "result"].map(
        {"win": "loss", "loss": "win", "draw": "win"})
    return games, changed, games.loc[today, "url"]


def test_results_in_the_same_event_do_not_change_form(games):
    before, after, urls = same_event_rewrite(games)
    assert not form_moved(before, after, build, urls)


# 3. Today's Elo is pre-game
def post_elo_rewrite(games, rows):
    changed = games.copy()
    changed.loc[rows, "white_post_elo"] += 150
    changed.loc[rows, "black_post_elo"] -= 150
    return games, changed, games.loc[rows, "url"]


def test_post_game_ratings_do_not_change_form(games):
    # Every game with a pre-game rating, which includes every game we predict. Others
    # are first games in an event, whose post-game rating is history for later events.
    before, after, urls = post_elo_rewrite(games, games["elo_diff"].notna())
    assert not form_moved(before, after, build, urls)


def test_post_game_ratings_never_reach_form_in_the_same_event(games):
    # Here every game in the event is changed, first games included.
    games = games[games["event_date"] <= EVENT]
    before, after, urls = post_elo_rewrite(games, games["event_date"] == EVENT)
    assert not form_moved(before, after, build, urls)


# 4. Newcomers
def test_players_without_history_have_zero_form(games, saved):
    played = with_ratings(games)
    played = played[~played["no_show"]]
    first = pd.concat([played.groupby(s)["event_date"].min() for s in ("white", "black")])
    first = first.groupby(level=0).min()
    checked = 0
    for side in ("white", "black"):
        debut = saved[saved["event_date"] <= saved[side].map(first).fillna("9999")]
        checked += len(debut)
        assert (debut[f"{side}_form"] == 0).all()
    assert checked > 1000


# 5 to 7. Rebuild form in altered ways and see what happens to its gain
def rebuild_form(games, curve=None, skip_events=0, simulate=False):
    """Separate implementation of form, with options to alter the history."""
    games = with_ratings(games[games["event_date"] < TEST_START])
    edge, slope = expected_curve(games) if curve is None else curve

    def expected(own, opponent, color):
        return 1 / (1 + np.exp(-(color * edge + slope * (own - opponent) / 400)))

    games["points"] = games["result"].map(POINTS)
    if simulate:  # results drawn from the ratings alone, so they hold no real form
        chance = expected(games["white_elo"], games["black_elo"], 1)
        games["points"] = (np.random.default_rng(0).random(len(games)) < chance).astype(float)
    history, rows = defaultdict(list), []  # one list of games per event
    for _, event in games.groupby("event_date", sort=True):
        for g in event[event["round"] >= 2].itertuples():
            row = {"url": g.url}
            for side in ("white", "black"):
                events = history[getattr(g, side)]
                past = [x for e in events[:len(events) - skip_events] for x in e][-FORM_GAMES:]
                value = 0.0
                if past:
                    pts, opp, color = np.array(past).T
                    gap = pts - expected(getattr(g, f"{side}_pre_elo"), opp, color)
                    value = gap.sum() / (len(past) + FORM_PRIOR)
                row[f"{side}_form"] = value
            rows.append(row)
        today = defaultdict(list)
        for g in event[~event["no_show"]].itertuples():
            today[g.white].append((g.points, g.black_elo, 1))
            today[g.black].append((1 - g.points, g.white_elo, -1))
        for player, played in today.items():
            history[player].append(played)
    out = pd.DataFrame(rows)
    return out.assign(form_diff=out["white_form"] - out["black_form"])


def form_variants(games):
    first_events = sorted(games["event_date"].unique())[:10]
    early = expected_curve(with_ratings(games[games["event_date"].isin(first_events)]))
    return {"real": rebuild_form(games), "fake history": rebuild_form(games, simulate=True),
            "skip last event": rebuild_form(games, skip_events=1),
            "early curve": rebuild_form(games, curve=early)}


def form_gains(variants, kind):
    """Validation log loss gained by each version of form over no form."""
    train = load_train(DATA / "features.csv.gz")
    without = event_losses(kind, OTHERS, train)
    return {name: (without - event_losses(kind, FEATURES, train.drop(columns=FORM).merge(
        form, on="url", validate="one_to_one"))).mean() for name, form in variants.items()}


@pytest.fixture(scope="module")
def variants(games):
    return form_variants(games)


@pytest.fixture(scope="module")
def gains(variants):
    return form_gains(variants, "logistic")


def test_separate_implementation_agrees(variants, saved):
    both = saved.merge(variants["real"], on="url", suffixes=("", "_check"))
    for f in FORM:
        assert np.allclose(both[f], both[f"{f}_check"], atol=2e-5)


def test_fake_history_loses_the_gain(gains):
    assert gains["fake history"] < 0.5 * gains["real"]


def test_skipping_the_last_event_keeps_part_of_the_gain(gains):
    assert gains["skip last event"] > 0.5 * gains["real"]


def test_gain_does_not_depend_on_the_curve_seeing_later_games(gains):
    assert gains["early curve"] > 0.9 * gains["real"]


# 8. Sabotage: deliberate leaks must be caught by tests 1 to 3
def test_sabotage_is_caught(games, monkeypatch):
    recent = games[games["event_date"] >= "2026-03-01"]
    assert games_using_today(recent, leak_today, monkeypatch) > 0
    before, after, urls = same_event_rewrite(games)
    assert form_moved(before, after, leak_today, urls)
    before, after, urls = post_elo_rewrite(recent, recent["elo_diff"].notna())
    assert not form_moved(before, after, build, urls)
    assert form_moved(before, after, leak_post_elo, urls)
