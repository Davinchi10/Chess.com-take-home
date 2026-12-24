"""Checks that pre-game ratings contain no post-game information.

Run after src/build_games.py:  python -m pytest tests
"""
from pathlib import Path

import pandas as pd
import pytest

DATA = Path(__file__).resolve().parents[1] / "data" / "processed"
POST_GAME = {"white_post_elo", "black_post_elo", "end_time", "moves_played", "ended_by"}


@pytest.fixture(scope="module")
def rows():
    """The rows we predict on."""
    return pd.read_csv(DATA / "games.csv.gz")


@pytest.fixture(scope="module")
def sides(rows):
    """One row per player per game, joined to post-game facts and the previous game."""
    games = pd.read_csv(DATA / "all_games.csv.gz")
    start = pd.to_datetime(games["start_time"]) - pd.Timestamp(0)
    games["start"] = start.dt.total_seconds()
    score = games["result"].map({"win": 1.0, "draw": 0.5, "loss": 0.0})
    facts = pd.concat([
        pd.DataFrame({
            "url": games["url"], "side": side, "event": games["event"],
            "player": games[side], "start": games["start"], "end": games["end_time"],
            "post": games[f"{side}_post_elo"], "moves_played": games["moves_played"],
            "ended_by": games["ended_by"],
            "score": score if side == "white" else 1 - score,
        }) for side in ("white", "black")
    ]).sort_values(["event", "player", "start"])
    by_player = facts.groupby(["event", "player"])
    facts["prev_end"] = by_player["end"].shift()
    facts["prev_post"] = by_player["post"].shift()
    pre = pd.concat([
        pd.DataFrame({
            "url": rows["url"], "side": side, "pre": rows[f"{side}_pre_elo"],
            "opp_pre": rows[f"{other}_pre_elo"],
        }) for side, other in (("white", "black"), ("black", "white"))
    ])
    return pre.merge(facts, on=["url", "side"], validate="one_to_one")


def unexplained_unchanged(sides):
    """Share of played, decisive games where a rating did not move.

    Skips games over by move 2 and wins by favorites of 400+, where no change is normal.
    """
    winner_edge = (sides["pre"] - sides["opp_pre"]) * sides["score"].map({1.0: 1, 0.0: -1})
    played = sides[(sides["score"] != 0.5) & (sides["moves_played"] > 2) & (winner_edge < 400)]
    return (played["pre"] == played["post"]).mean()


def wrong_direction(sides):
    """Share of games where a winner dropped or a loser gained."""
    change = sides["post"] - sides["pre"]
    return (((sides["score"] == 1) & (change < 0)) | ((sides["score"] == 0) & (change > 0))).mean()


def test_no_blanks_round_1_or_post_game_columns(rows):
    assert not rows.isna().any().any()
    assert rows["round"].min() >= 2
    assert rows["url"].is_unique
    assert not POST_GAME & set(rows.columns)


def test_rating_comes_from_a_game_that_had_already_ended(sides):
    assert (sides["prev_end"] <= sides["start"]).all()
    # Ordered here by start time, independently of the round numbers used in the build.
    assert (sides["pre"] == sides["prev_post"]).all()


def test_no_shows_are_removed_but_played_resignations_kept(sides):
    early = sides[sides["moves_played"] <= 2]
    assert not (early["ended_by"] == "timeout").any()
    resigned = early[early["ended_by"] == "resigned"]
    assert len(resigned) and (resigned["moves_played"] > 0).all()


def test_pre_and_post_ratings_differ(sides):
    assert unexplained_unchanged(sides) < 0.01


def test_ratings_move_in_the_right_direction(sides):
    # Rare exceptions: the player finished another blitz game between rounds.
    assert wrong_direction(sides) < 0.001


def test_sabotage_is_detected(sides):
    """Swap in post-game ratings on purpose: the checks above must notice."""
    leaked = sides.copy()
    hit = leaked.sample(frac=0.02, random_state=0).index
    leaked.loc[hit, "pre"] = leaked.loc[hit, "post"]
    assert unexplained_unchanged(leaked) >= 0.01
    assert not (leaked["pre"] == leaked["prev_post"]).all()
