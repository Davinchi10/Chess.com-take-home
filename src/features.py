"""Build the model features, using only games finished before each round starts.

Games are replayed in order. For each round, features are computed for every game
first, and only then are that round's results added to the history.

"hot"  = points scored minus points expected from the ratings, in this event so far.
"form" = the same over a player's last 33 games in earlier Titled Tuesdays, but
         judged against their CURRENT rating. If the rating has already caught up
         with strong results, those results no longer count as good form.

No-show wins count towards the standings, as they do in the event, but not towards
hot or form because no real game was played.
"""
from collections import defaultdict, deque

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from build_games import GZIP, OUT, is_no_show

POINTS = {"win": 1.0, "draw": 0.5, "loss": 0.0}
# The expected-score curve is fitted on games before the first validation fold.
EXPECTATION_END = "2026-04-14"
FORM_GAMES = 33  # about three events
FORM_PRIOR = 10  # shrinks form towards zero when a player has few past games

KEYS = ["event_date", "event", "round", "url", "white", "black", "result"]
FEATURES = [
    "elo_diff", "avg_elo",
    "white_form", "black_form", "form_diff",
    "white_hot", "black_hot", "hot_diff",
    "white_vs_first", "black_vs_first", "white_vs_third", "black_vs_third",
]


def with_ratings(games):
    """Add the ratings used as history, and mark no-shows."""
    # A player's first game in an event has no pre-game rating (round 1 and late
    # joiners). Those games are never predicted. Their post-game rating is a close
    # stand-in, used only as history for later rounds and events.
    return games.assign(
        no_show=is_no_show(games),
        white_elo=games["white_pre_elo"].fillna(games["white_post_elo"]),
        black_elo=games["black_pre_elo"].fillna(games["black_post_elo"]))


def expected_curve(games):
    """Fit White's expected points: sigmoid(edge + slope * rating difference / 400)."""
    use = games[(games["event_date"] < EXPECTATION_END) & (games["round"] >= 2)
                & games["elo_diff"].notna() & ~games["no_show"]]
    x = (use["elo_diff"] / 400).to_numpy()[:, None]
    y = use["result"].map(POINTS).to_numpy()
    # A draw is half a win and half a loss.
    model = LogisticRegression().fit(
        np.vstack([x, x]), np.r_[np.ones(len(y)), np.zeros(len(y))],
        sample_weight=np.r_[y, 1 - y])
    return model.intercept_[0], model.coef_[0, 0]


def sigmoid(x):
    return 1 / (1 + np.exp(-x))


def form(history, elo_now, edge, slope):
    """Average points above expectation, as if today's rating had applied then."""
    if not history:
        return 0.0
    points, opponent_elo, color = np.array(history).T  # color: +1 White, -1 Black
    expected = sigmoid(color * edge + slope * (elo_now - opponent_elo) / 400)
    return (points - expected).sum() / (len(history) + FORM_PRIOR)


def gap_to_place(ranking, player, points, place):
    """Points ahead (+) or behind (-) the given place among all the other players."""
    others = [s for s, p in ranking[:place + 1] if p != player]
    return points - others[place - 1] if len(others) >= place else 0.0


def build(games):
    games = with_ratings(games)
    edge, slope = expected_curve(games)
    games["expected"] = sigmoid(edge + slope * (games["white_elo"] - games["black_elo"]) / 400)
    past = defaultdict(lambda: deque(maxlen=FORM_GAMES))
    rows = []
    for _, event in games.groupby("event_date", sort=True):
        score, hot = defaultdict(float), defaultdict(float)
        for _, rnd in event.groupby("round", sort=True):
            rnd = list(rnd.itertuples(index=False))
            ranking = sorted(((s, p) for p, s in score.items()), reverse=True)[:4]
            for g in rnd:
                f = {"url": g.url}
                for side, p, elo in (("white", g.white, g.white_pre_elo),
                                     ("black", g.black, g.black_pre_elo)):
                    f[f"{side}_form"] = form(past[p], elo, edge, slope)
                    f[f"{side}_hot"] = hot[p]
                    f[f"{side}_vs_first"] = gap_to_place(ranking, p, score[p], 1)
                    f[f"{side}_vs_third"] = gap_to_place(ranking, p, score[p], 3)
                rows.append(f)
            for g in rnd:
                points = POINTS[g.result]
                score[g.white] += points
                score[g.black] += 1 - points
                if not g.no_show:
                    hot[g.white] += points - g.expected
                    hot[g.black] -= points - g.expected
        # Form covers earlier events only, so it is updated once the event is over.
        for g in event[~event["no_show"]].itertuples(index=False):
            points = POINTS[g.result]
            past[g.white].append((points, g.black_elo, 1))
            past[g.black].append((1 - points, g.white_elo, -1))
    out = games.merge(pd.DataFrame(rows), on="url", validate="one_to_one")
    for name in ("hot", "form"):
        out[f"{name}_diff"] = out[f"white_{name}"] - out[f"black_{name}"]
    out["avg_elo"] = (out["white_pre_elo"] + out["black_pre_elo"]) / 2
    return out


def main():
    features = build(pd.read_csv(OUT / "all_games.csv.gz"))
    keep = pd.read_csv(OUT / "games.csv.gz", usecols=["url"])
    features = keep.merge(features, on="url", validate="one_to_one")[KEYS + FEATURES]
    features.round(5).to_csv(OUT / "features.csv.gz", index=False, compression=GZIP)
    print(f"{len(features)} games, {len(FEATURES)} features")


if __name__ == "__main__":
    main()
