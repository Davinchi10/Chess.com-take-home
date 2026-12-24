"""Final evaluation: train on the full training period, score the test set once.

Features, settings and the preferred model (logistic regression, by the rule that a
near-tie goes to the simpler model) were fixed on validation before this was run.
"""
import numpy as np
import pandas as pd

from evaluate import CLASSES, log_loss, one_hot, summary
from features import FEATURES
from importance import compare, fit_model
from models import FEATURE_FILE, ROOT
from split import load_test, load_train


def main():
    train, test = load_train(FEATURE_FILE), load_test(FEATURE_FILE)
    assert train["event_date"].max() < test["event_date"].min()
    y = test["result"]
    rates = train["result"].value_counts(normalize=True)[CLASSES].to_numpy()
    predictions = {
        "average rates": np.tile(rates, (len(test), 1)),
        "baseline (Elo only)": fit_model("logistic", train[["elo_diff"]], train["result"])(test[["elo_diff"]]),
        "logistic regression": fit_model("logistic", train[FEATURES], train["result"])(test[FEATURES]),
        "LightGBM": fit_model("lightgbm", train[FEATURES], train["result"])(test[FEATURES]),
    }
    print(f"Train: {len(train)} games, {train['event'].nunique()} events. "
          f"Test: {len(test)} games, {test['event'].nunique()} events.")
    scores = pd.DataFrame({m: summary(y, p) for m, p in predictions.items()}).T
    print(scores.round(5).to_string())

    events = {m: pd.Series({e: log_loss(g["result"], p[g.index])
                            for e, g in test.groupby("event_date")})
              for m, p in predictions.items()}
    print("\nGain in log loss per event")
    for worse, better in [("baseline (Elo only)", "logistic regression"),
                          ("baseline (Elo only)", "LightGBM"),
                          ("logistic regression", "LightGBM")]:
        gain, error = compare(events[worse], events[better])
        wins = (events[worse] > events[better]).sum()
        print(f"  {better} over {worse}: {gain:+.5f} +/- {error:.5f}, "
              f"better in {wins}/{len(events[worse])}")

    actual = one_hot(y)
    for m in ("baseline (Elo only)", "logistic regression", "LightGBM"):
        p = predictions[m]
        picks = pd.Series(np.array(CLASSES)[p.argmax(axis=1)]).value_counts().to_dict()
        print(f"\n{m}: picks {picks}")
        for k, c in enumerate(CLASSES):
            groups = np.array_split(np.argsort(p[:, k], kind="stable"), 5)
            print(f"  {c:5s}" + "".join(
                f"  {p[i, k].mean():.3f}/{actual[i, k].mean():.3f}" for i in groups),
                "  (predicted/actual, lowest to highest fifth)")
    scores.rename_axis("model").round(5).to_csv(ROOT / "reports" / "test.csv")


if __name__ == "__main__":
    main()
