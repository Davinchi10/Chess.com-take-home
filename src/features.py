"""Build the model features, using only games finished before each round starts.

Games are replayed in order. For each round, features are computed for every game
first, and only then are that round's results added to the history.

"Residual" means points scored minus points expected from the ratings, so a strong
player beating weak opponents is not mistaken for a player on a hot streak.
No-show wins count towards the tournament score, as they do in the event, but not
towards streaks or residuals because no real game was played.
"""
from collections import defaultdict

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from build_games import GZIP, OUT, is_no_show

POINTS = {"win": 1.0, "draw": 0.5, "loss": 0.0}
# Expected scores are fitted on games before the first validation fold.
EXPECTATION_END = "2026-04-14"
H2H_PRIOR = 2  # shrinks head-to-head towards zero when there are few meetings
LATE_ROUND = 10  # the last two rounds, when standings may change how players approach a game

KEYS = ["event_date", "event", "round", "url", "white", "black", "result"]
FEATURES = [
    "elo_diff", "avg_elo", "round",
    "white_score", "black_score", "score_diff",
    "white_streak", "black_streak", "streak_diff",
    "white_hot", "black_hot", "hot_diff",
    "white_vs_first", "black_vs_first", "white_vs_third", "black_vs_third",
    "leader_late", "chaser_late",
    "h2h_games", "h2h_residual",
]


def expected_score(games):
    """White's expected points given the rating difference."""
    # Round 1 has no pre-game rating. Its post-game rating is a close stand-in and is
    # only ever used as history for later rounds.
    white = games["white_pre_elo"].fillna(games["white_post_elo"])
    black = games["black_pre_elo"].fillna(games["black_post_elo"])
    x = ((white - black) / 400).to_numpy()[:, None]
    y = games["result"].map(POINTS).to_numpy()
    fit = ((games["event_date"] < EXPECTATION_END) & games["elo_diff"].notna()
           & ~games["no_show"]).to_numpy()
    # A draw is half a win and half a loss.
    n = fit.sum()
    model = LogisticRegression().fit(
        np.vstack([x[fit], x[fit]]), np.r_[np.ones(n), np.zeros(n)],
        sample_weight=np.r_[y[fit], 1 - y[fit]])
    return model.predict_proba(x)[:, 1]


def next_streak(streak, points):
    """Wins count up, losses count down, and a draw resets to zero."""
    if points == 1:
        return max(streak, 0) + 1
    if points == 0:
        return min(streak, 0) - 1
    return 0


def gap_to_place(ranking, player, points, place):
    """Points ahead (+) or behind (-) the given place among all the other players."""
    others = [s for s, p in ranking[:place + 1] if p != player]
    return points - others[place - 1] if len(others) >= place else 0.0


def add_scenarios(out):
    """Flags for late games where the standings could change how a player plays."""
    late = out["round"] >= LATE_ROUND
    # Sole leader: a draw may be enough to stay ahead.
    out["leader_late"] = (late & ((out["white_vs_first"] > 0) | (out["black_vs_first"] > 0))).astype(int)
    # Just outside the top three, within one win of it.
    chasing = [out[f"{s}_vs_third"].between(-1, -0.5) for s in ("white", "black")]
    out["chaser_late"] = (late & (chasing[0] | chasing[1])).astype(int)
    return out


def build(games):
    games = games.assign(no_show=is_no_show(games))
    games["expected"] = expected_score(games)
    h2h = defaultdict(lambda: [0, 0.0])  # games, residual for the first name
    rows = []
    for _, event in games.groupby("event_date", sort=True):
        score, streak, hot = defaultdict(float), defaultdict(int), defaultdict(float)
        for _, rnd in event.groupby("round", sort=True):
            rnd = list(rnd.itertuples(index=False))
            ranking = sorted(((s, p) for p, s in score.items()), reverse=True)[:4]
            for g in rnd:
                f = {"url": g.url}
                for side, p in (("white", g.white), ("black", g.black)):
                    f[f"{side}_score"] = score[p]
                    f[f"{side}_streak"] = streak[p]
                    f[f"{side}_hot"] = hot[p]
                    f[f"{side}_vs_first"] = gap_to_place(ranking, p, score[p], 1)
                    f[f"{side}_vs_third"] = gap_to_place(ranking, p, score[p], 3)
                first, second = sorted((g.white, g.black))
                n, resid = h2h[first, second]
                f["h2h_games"] = n
                f["h2h_residual"] = (resid if g.white == first else -resid) / (n + H2H_PRIOR)
                rows.append(f)
            for g in rnd:
                points = POINTS[g.result]
                score[g.white] += points
                score[g.black] += 1 - points
                if g.no_show:
                    continue
                resid = points - g.expected
                for p, pts, r in ((g.white, points, resid), (g.black, 1 - points, -resid)):
                    streak[p] = next_streak(streak[p], pts)
                    hot[p] += r
                first, second = sorted((g.white, g.black))
                h2h[first, second][0] += 1
                h2h[first, second][1] += resid if g.white == first else -resid
    out = games.merge(pd.DataFrame(rows), on="url", validate="one_to_one")
    for name in ("score", "streak", "hot"):
        out[f"{name}_diff"] = out[f"white_{name}"] - out[f"black_{name}"]
    out["avg_elo"] = (out["white_pre_elo"] + out["black_pre_elo"]) / 2
    return add_scenarios(out)


def main():
    features = build(pd.read_csv(OUT / "all_games.csv.gz"))
    keep = pd.read_csv(OUT / "games.csv.gz", usecols=["url"])
    features = keep.merge(features, on="url", validate="one_to_one")[KEYS + FEATURES]
    features.round(5).to_csv(OUT / "features.csv.gz", index=False, compression=GZIP)
    print(f"{len(features)} games, {len(FEATURES)} features")


if __name__ == "__main__":
    main()
