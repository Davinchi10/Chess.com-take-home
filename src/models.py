"""Compare the baseline, full logistic regression and LightGBM by rolling validation.

Every model uses the same four folds inside the training period. Test games are
not used here. LightGBM uses one number of trees for all folds: the number with the
lowest log loss averaged over the folds.
"""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from evaluate import CLASSES, log_loss, one_hot, summary
from features import FEATURES
from split import load_train, rolling_folds

ROOT = Path(__file__).resolve().parents[1]
FEATURE_FILE = ROOT / "data" / "processed" / "features.csv.gz"
LEAVES = [7, 15, 31]
MAX_TREES = 800
LGB_PARAMS = {
    "objective": "multiclass", "num_class": 3, "learning_rate": 0.03,
    "min_data_in_leaf": 200, "seed": 0, "deterministic": True,
    "force_row_wise": True, "num_threads": 2, "verbose": -1,
}


def codes(y):
    return one_hot(y).argmax(axis=1)


def logistic(columns):
    """Validation predictions, one array per fold."""
    out = []
    for fit, val in rolling_folds(load_train(FEATURE_FILE)):
        model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))
        model.fit(fit[columns], fit["result"])
        assert list(model.classes_) == CLASSES
        out.append(model.predict_proba(val[columns]))
    return out


def lightgbm(leaves):
    """Return (best number of trees, average log loss by trees, predictions per fold)."""
    import lightgbm as lgb

    boosters, curves = [], []
    folds = list(rolling_folds(load_train(FEATURE_FILE)))
    for fit, val in folds:
        data = lgb.Dataset(fit[FEATURES], codes(fit["result"]))
        history = {}
        boosters.append(lgb.train(
            {**LGB_PARAMS, "num_leaves": leaves}, data, MAX_TREES,
            valid_sets=[data.create_valid(val[FEATURES], codes(val["result"]))],
            callbacks=[lgb.record_evaluation(history)]))
        curves.append(history["valid_0"]["multi_logloss"])
    curve = np.mean(curves, axis=0)
    best = int(curve.argmin()) + 1
    return best, curve, [b.predict(v[FEATURES], num_iteration=best)
                         for b, (_, v) in zip(boosters, folds)]


def main():
    vals = [val for _, val in rolling_folds(load_train(FEATURE_FILE))]
    predictions = {"baseline (Elo only)": logistic(["elo_diff"]),
                   "logistic, all features": logistic(FEATURES)}
    with ProcessPoolExecutor(len(LEAVES)) as pool:
        for leaves, (best, curve, p) in zip(LEAVES, pool.map(lightgbm, LEAVES)):
            predictions[f"LightGBM, {leaves} leaves"] = p
            print(f"LightGBM {leaves} leaves: best at {best} trees ({curve.min():.5f}); "
                  f"at {MAX_TREES}: {curve[-1]:.5f}")

    rows = [{"model": m, "fold": i, **summary(v["result"], p)}
            for m, ps in predictions.items() for i, (v, p) in enumerate(zip(vals, ps), 1)]
    scores = pd.DataFrame(rows)
    order = list(predictions)
    print("\nMean over folds")
    print(scores.drop(columns="fold").groupby("model").mean().loc[order].round(5).to_string())
    print("\nLog loss by fold")
    print(scores.pivot(index="model", columns="fold", values="log_loss").loc[order].round(5).to_string())

    # Compare models event by event, since games within an event are related.
    val = pd.concat(vals, ignore_index=True)
    by_event = pd.DataFrame({
        m: pd.Series({e: log_loss(g["result"], np.vstack(ps)[g.index])
                      for e, g in val.groupby("event_date")})
        for m, ps in predictions.items()})
    print("\nImprovement over other models, per event (positive = first model better)")
    for a in order[1:]:
        for b in order[:2]:
            if a != b:
                d = by_event[b] - by_event[a]
                print(f"  {a} vs {b}: {d.mean():+.5f} +/- {d.std(ddof=1) / len(d) ** .5:.5f}, "
                      f"better in {(d > 0).sum()}/{len(d)} events")
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    scores.round(5).to_csv(out / "validation.csv", index=False)
    return val, predictions


if __name__ == "__main__":
    main()
