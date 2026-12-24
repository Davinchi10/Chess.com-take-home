"""Turn the cached rounds into one row per game with true pre-game ratings.

The API stores each player's rating AFTER the game. A player's pre-game rating is
therefore the rating recorded with their previous game in the same event. Round 1
has no previous game in the event, so it is not predicted, only used as history.

Games lost on time by move 2, or resigned before anyone moved, are no-shows. They
are not predicted either, but stay in the history because the win still counts
towards the tournament score. Resignations after a move are kept: they can be
genuine results, such as a mouse slip.
"""
import gzip
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
GZIP = {"method": "gzip", "mtime": 0}  # identical data gives identical files
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "processed"
DRAWS = {"agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient"}


NO_SHOW_MAX_MOVE = 2


def moves_played(fen):
    """Move number reached: 0 if nobody moved, 1 after 1. e4 or 1. e4 e5, and so on."""
    fields = fen.split()
    plies = 2 * (int(fields[5]) - 1) + (fields[1] == "b")
    return (plies + 1) // 2


def ended_by(game):
    """How the game ended: the loser's result code, or the type of draw."""
    w, b = game["white"]["result"], game["black"]["result"]
    return b if w == "win" else w


def outcome(game):
    w, b = game["white"]["result"], game["black"]["result"]
    if w == "win":
        return "win"
    if b == "win":
        return "loss"
    if w in DRAWS and b in DRAWS:
        return "draw"
    raise ValueError(f"unexpected results {w}/{b} in {game['url']}")


def load_games():
    rows = []
    for e in json.loads((RAW / "events.json").read_text()):
        for path in sorted((RAW / e["slug"]).glob("round_*.json.gz")):
            with gzip.open(path, "rt") as f:
                games = json.load(f)
            for g in games:
                h = g["pgn_headers"]
                rows.append({
                    "event_date": e["date"], "event": e["slug"],
                    "round": int(path.name[6:8]), "url": g["url"],
                    "start_time": f"{h['UTCDate'].replace('.', '-')} {h['UTCTime']}",
                    "end_time": g["end_time"], "time_control": g["time_control"],
                    "rules": g["rules"], "rated": g["rated"],
                    "white": g["white"]["username"].lower(),
                    "black": g["black"]["username"].lower(),
                    "white_post_elo": g["white"]["rating"],
                    "black_post_elo": g["black"]["rating"],
                    "result": outcome(g),  # from White's point of view
                    "moves_played": moves_played(g["fen"]),  # post-game
                    "ended_by": ended_by(g),  # post-game
                })
    return pd.DataFrame(rows)


def add_pregame_elo(games):
    sides = pd.concat([
        games[["event", "round", "url", side, f"{side}_post_elo"]]
        .set_axis(["event", "round", "url", "player", "post_elo"], axis=1)
        .assign(side=side)
        for side in ("white", "black")
    ]).sort_values(["event", "player", "round"])
    prev = sides.groupby(["event", "player"])
    sides["pre_elo"] = prev["post_elo"].shift()
    sides["prev_round"] = prev["round"].shift()
    for side in ("white", "black"):
        s = sides[sides["side"] == side].set_index("url")
        games[f"{side}_pre_elo"] = games["url"].map(s["pre_elo"])
        games[f"{side}_prev_round"] = games["url"].map(s["prev_round"])
    games["elo_diff"] = games["white_pre_elo"] - games["black_pre_elo"]
    return games


def is_no_show(games):
    timed_out = (games["ended_by"] == "timeout") & (games["moves_played"] <= NO_SHOW_MAX_MOVE)
    resigned_unplayed = (games["ended_by"] == "resigned") & (games["moves_played"] == 0)
    return timed_out | resigned_unplayed


def main():
    games = load_games()
    assert games["url"].is_unique, "duplicate games"
    games = add_pregame_elo(games).sort_values(["event_date", "round", "start_time", "url"])
    OUT.mkdir(parents=True, exist_ok=True)
    # All rounds, including post-game columns: for building history features only.
    games.to_csv(OUT / "all_games.csv.gz", index=False, compression=GZIP)
    # Rows to predict: round 2 onwards, both ratings known, actually played, and
    # without post-game columns.
    usable = games[(games["round"] >= 2) & games["elo_diff"].notna()]
    no_show = is_no_show(usable)
    usable = usable[~no_show]
    usable = usable.drop(columns=["white_post_elo", "black_post_elo", "end_time",
                                  "moves_played", "ended_by"])
    usable.to_csv(OUT / "games.csv.gz", index=False, compression=GZIP)
    print(f"{games['event'].nunique()} events, {len(games)} games, "
          f"{no_show.sum()} no-shows removed, "
          f"{len(usable)} usable from round 2")


if __name__ == "__main__":
    main()
