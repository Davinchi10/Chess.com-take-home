"""Metrics shared by every model. Probability columns follow CLASSES."""
import numpy as np

CLASSES = ["draw", "loss", "win"]  # alphabetical, as scikit-learn orders them


def one_hot(y):
    return (np.asarray(y)[:, None] == np.array(CLASSES)).astype(float)


def log_loss(y, p):
    return float(-np.log((np.clip(p, 1e-15, 1) * one_hot(y)).sum(axis=1)).mean())


def brier(y, p):
    return float(((p - one_hot(y)) ** 2).sum(axis=1).mean())


def accuracy(y, p):
    return float((np.array(CLASSES)[p.argmax(axis=1)] == np.asarray(y)).mean())


def calibration_error(y, p, bins=10):
    """Average gap between predicted and actual rates, over equal-sized bins and classes."""
    actual, gaps = one_hot(y), []
    for k in range(len(CLASSES)):
        for idx in np.array_split(np.argsort(p[:, k], kind="stable"), bins):
            gaps.append(abs(p[idx, k].mean() - actual[idx, k].mean()))
    return float(np.mean(gaps))


def summary(y, p):
    return {"log_loss": log_loss(y, p), "accuracy": accuracy(y, p),
            "brier": brier(y, p), "calibration_error": calibration_error(y, p)}
