"""Baseline: logistic regression on the pre-game rating difference only.

Scored with rolling validation inside the training period. Always predicting the
average win/draw/loss rates is the reference. Test games are not used here.
"""
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from evaluate import CLASSES, summary
from split import load_train, rolling_folds

FEATURES = ["elo_diff"]


def make_model():
    return make_pipeline(StandardScaler(), LogisticRegression())


def main():
    rows, ys, ps = [], [], []
    for fold, (fit, val) in enumerate(rolling_folds(load_train()), 1):
        model = make_model().fit(fit[FEATURES], fit["result"])
        assert list(model.classes_) == CLASSES
        rates = fit["result"].value_counts(normalize=True)[CLASSES].to_numpy()
        predictions = {"average rates": np.tile(rates, (len(val), 1)),
                       "baseline": model.predict_proba(val[FEATURES])}
        for name, p in predictions.items():
            rows.append({"model": name, "fold": fold, **summary(val["result"], p)})
        ys.append(val[["elo_diff", "result"]])
        ps.append(predictions["baseline"])

    scores = pd.DataFrame(rows)
    print(scores.round(4).to_string(index=False))
    print("\nMean over folds")
    print(scores.drop(columns="fold").groupby("model").mean().round(4).to_string())

    val, p = pd.concat(ys, ignore_index=True), np.vstack(ps)
    picks = pd.Series(np.array(CLASSES)[p.argmax(axis=1)])
    print(f"\nMost likely outcome picked: {picks.value_counts().to_dict()}")
    print("\nPredicted vs actual, by rating difference")
    table = pd.DataFrame(p, columns=[f"pred_{c}" for c in CLASSES])
    for c in CLASSES:
        table[f"actual_{c}"] = (val["result"] == c).astype(float)
    bands = pd.cut(val["elo_diff"], [-3000, -400, -200, -100, 0, 100, 200, 400, 3000])
    out = table.groupby(bands, observed=True).mean()
    out.insert(0, "games", bands.value_counts().sort_index())
    print(out.round(3).to_string())


if __name__ == "__main__":
    main()
