"""How much each feature matters to both models, measured on the validation folds.

1. Shuffle one feature: how much worse do the trained model's predictions get?
2. Remove a group of related features and retrain.
3. Add a group to the rating difference alone and retrain.
Test games are not used here.
"""
from concurrent.futures import ProcessPoolExecutor

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from evaluate import CLASSES, log_loss
from features import FEATURES
from models import FEATURE_FILE, LGB_PARAMS, ROOT, codes
from split import load_train, rolling_folds

LEAVES, TREES, SHUFFLES = 7, 152, 5  # best LightGBM settings from models.py
GROUPS = {
    "rating difference": ["elo_diff"],
    "average rating": ["avg_elo"],
    "form": ["white_form", "black_form", "form_diff"],
    "hot hand": ["white_hot", "black_hot", "hot_diff"],
    "standings": ["white_vs_first", "black_vs_first", "white_vs_third", "black_vs_third"],
}
MODELS = ["logistic", "lightgbm"]


def fit_model(kind, x, y):
    """Return a function giving probabilities in CLASSES order."""
    if kind == "logistic":
        model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000)).fit(x, y)
        return model.predict_proba
    booster = lgb.train({**LGB_PARAMS, "num_leaves": LEAVES}, lgb.Dataset(x, codes(y)), TREES)
    return booster.predict


def event_losses(kind, columns, frame=None):
    """Validation log loss for each event."""
    frame = load_train(FEATURE_FILE) if frame is None else frame
    out = {}
    for fit, val in rolling_folds(frame):
        p = fit_model(kind, fit[columns], fit["result"])(val[columns])
        val = val.reset_index(drop=True)
        for event, g in val.groupby("event_date"):
            out[event] = log_loss(g["result"], p[g.index])
    return pd.Series(out)


def shuffle_importance(kind):
    rng = np.random.default_rng(0)
    rows = []
    for fit, val in rolling_folds(load_train(FEATURE_FILE)):
        predict = fit_model(kind, fit[FEATURES], fit["result"])
        base = log_loss(val["result"], predict(val[FEATURES]))
        row = {}
        for f in FEATURES:
            losses = []
            for _ in range(SHUFFLES):
                x = val[FEATURES].copy()
                x[f] = rng.permutation(x[f].to_numpy())
                losses.append(log_loss(val["result"], predict(x)))
            row[f] = np.mean(losses) - base
        rows.append(row)
    return pd.DataFrame(rows).mean()


def compare(worse, better):
    """Average per-event gain in log loss from `worse` to `better`, with its error."""
    d = worse - better
    return d.mean(), d.std(ddof=1) / len(d) ** 0.5


def main():
    jobs = {(k, "all", ""): FEATURES for k in MODELS}
    jobs |= {(k, "elo", ""): ["elo_diff"] for k in MODELS}
    for k in MODELS:
        for name, cols in GROUPS.items():
            jobs[k, "remove", name] = [f for f in FEATURES if f not in cols]
            if name != "rating difference":
                jobs[k, "add", name] = ["elo_diff"] + cols
    with ProcessPoolExecutor(4) as pool:
        shuffles = {k: pool.submit(shuffle_importance, k) for k in MODELS}
        losses = dict(zip(jobs, pool.map(event_losses, [j[0] for j in jobs], jobs.values())))
        shuffled = pd.DataFrame({k: s.result() for k, s in shuffles.items()})

    print("Log loss increase x1000 when one feature is shuffled")
    print((shuffled * 1000).sort_values("lightgbm", ascending=False).round(2).to_string())
    rows = []
    for k in MODELS:
        for name in GROUPS:
            lost = compare(losses[k, "remove", name], losses[k, "all", ""])
            row = {"model": k, "group": name, "lost_if_removed": lost[0], "lost_error": lost[1]}
            if name != "rating difference":
                gain = compare(losses[k, "elo", ""], losses[k, "add", name])
                row |= {"gained_over_elo": gain[0], "gained_error": gain[1]}
            rows.append(row)
    table = pd.DataFrame(rows)
    shown = table.set_index(["model", "group"]) * 1000
    print("\nLog loss x1000: cost of removing a group, and gain from adding it to Elo alone")
    print(shown.round(2).to_string())
    shuffled.rename_axis("feature").round(6).to_csv(ROOT / "reports" / "importance_shuffle.csv")
    table.round(6).to_csv(ROOT / "reports" / "importance_groups.csv", index=False)


if __name__ == "__main__":
    main()
