"""resmom/signal.py -- PURE residual-momentum scoring for the H2 book.

For each name over a trailing RESID_WINDOW of daily returns:
  1. build the EQUAL-WEIGHT SAME-SECTOR index from the universe itself,
     EXCLUDING the name (ex-self), day by day over the names with a finite
     return that day;
  2. OLS-regress the name's returns on [1, market, ex-self sector index] over
     the rows where all three are finite;
  3. residual e_t = r_t - (b_mkt * mkt_t + b_sec * sec_t) -- the estimated
     INTERCEPT IS NOT SUBTRACTED (Blitz-Huij-Martens: the residual keeps the
     name's alpha). This is structural, not cosmetic: subtracting the
     intercept forces the full-window OLS residuals to sum to ~0, and because
     the formation block spans most of the regression window, the "momentum"
     score would mechanically collapse to MINUS the skipped month -- a
     short-term reversal signal, the exact construction bias the H1
     post-mortem warns about;
  4. score = sum(e over the formation rows) / std(e over the formation rows)
     -- the Blitz-Huij-Martens scaling (std is translation-invariant, so the
     alpha level does not distort the denominator).

Formation rows for a combo (form_start_m, form_end_m) are the half-open row
block [W - form_start_m*MONTH_DAYS, W - (form_end_m - 1)*MONTH_DAYS) of the
window (W = window length; see resmom/params.py for the declared notation).

Honesty rules: a name with fewer than MIN_OBS_FRAC of the usable rows (in the
regression window or in the formation block) is NaN -- excluded, never
guessed; a degenerate residual std (exactly-collinear name) is NaN, never a
divide-by-tiny artifact. `residualize=False` computes the SAME formula on RAW
returns -- the pre-declared construction-bias diagnostic, never selectable as
the trading signal. Native numpy in / numpy out; no IO, no settings.
"""

from __future__ import annotations

import numpy as np

from resmom.params import MIN_OBS_FRAC, MONTH_DAYS

_STD_EPS = 1e-12  # residual std at/below this is degenerate -> NaN score


def sector_index_ex_self(
    returns_window: np.ndarray,
    sector_labels: list[str | None],
) -> np.ndarray:
    """(T, N) matrix whose column j is the equal-weight mean daily return of
    j's sector EXCLUDING j (NaN where no same-sector peer has a finite return
    that day, or where j has no known sector)."""
    R = np.asarray(returns_window, dtype=float)
    if R.ndim != 2 or len(sector_labels) != R.shape[1]:
        raise ValueError("returns_window must be (T, N) with one sector label per column")
    T, N = R.shape
    out = np.full((T, N), np.nan, dtype=float)

    finite = np.isfinite(R)
    filled = np.where(finite, R, 0.0)

    groups: dict[str, list[int]] = {}
    for j, s in enumerate(sector_labels):
        if s and s != "Unknown":
            groups.setdefault(str(s), []).append(j)

    for cols in groups.values():
        if len(cols) < 2:
            continue  # no ex-self peer possible
        sub_sum = filled[:, cols].sum(axis=1)
        sub_cnt = finite[:, cols].sum(axis=1).astype(float)
        for j in cols:
            cnt = sub_cnt - finite[:, j]
            s = sub_sum - filled[:, j]
            with np.errstate(invalid="ignore", divide="ignore"):
                col = np.where(cnt > 0, s / np.where(cnt > 0, cnt, 1.0), np.nan)
            out[:, j] = col
    return out


def formation_rows(window_len: int, form_start_m: int, form_end_m: int) -> tuple[int, int]:
    """Half-open [lo, hi) row block of the formation months inside a window of
    `window_len` rows (last row = the rebalance day t)."""
    if form_start_m < form_end_m or form_end_m < 1:
        raise ValueError("need form_start_m >= form_end_m >= 1")
    lo = window_len - form_start_m * MONTH_DAYS
    hi = window_len - (form_end_m - 1) * MONTH_DAYS
    if lo < 0:
        raise ValueError(
            f"window of {window_len} rows too short for a {form_start_m}-month formation"
        )
    return lo, hi


def residual_momentum_scores(
    returns_window: np.ndarray,
    market_window: np.ndarray,
    sector_labels: list[str | None],
    form_start_m: int,
    form_end_m: int,
    min_obs_frac: float = MIN_OBS_FRAC,
    residualize: bool = True,
) -> np.ndarray:
    """Per-column residual-momentum scores.

    returns_window: (T, N) daily returns (NaN = missing).
    market_window:  (T,)  market daily returns (NaN = missing).
    sector_labels:  sector per column (None/'Unknown' -> excluded).
    Returns (N,) float array; NaN = excluded (insufficient obs, no sector
    peer, or degenerate residual std), never guessed.
    """
    R = np.asarray(returns_window, dtype=float)
    m = np.asarray(market_window, dtype=float).reshape(-1)
    if R.ndim != 2 or m.shape[0] != R.shape[0]:
        raise ValueError("returns_window must be (T, N) with market_window of length T")
    T, N = R.shape

    lo, hi = formation_rows(T, form_start_m, form_end_m)
    form_len = hi - lo

    mkt_ok = np.isfinite(m)
    n_mkt = int(mkt_ok.sum())
    out = np.full(N, np.nan, dtype=float)
    if n_mkt < 4:
        return out
    min_reg_obs = max(4, int(np.ceil(min_obs_frac * n_mkt)))
    min_form_obs = max(2, int(np.ceil(min_obs_frac * form_len)))

    sec = sector_index_ex_self(R, sector_labels) if residualize else None

    for j in range(N):
        rj = R[:, j]
        resid = np.full(T, np.nan, dtype=float)
        if residualize:
            ok = mkt_ok & np.isfinite(rj) & np.isfinite(sec[:, j])
            n = int(ok.sum())
            if n < min_reg_obs:
                continue
            X = np.column_stack([np.ones(n), m[ok], sec[ok, j]])
            coef, *_ = np.linalg.lstsq(X, rj[ok], rcond=None)
            # keep the alpha in the residual (see module docstring, step 3)
            resid[ok] = rj[ok] - (coef[1] * m[ok] + coef[2] * sec[ok, j])
        else:
            ok = np.isfinite(rj)
            if int(ok.sum()) < min_reg_obs:
                continue
            resid[ok] = rj[ok]

        ef = resid[lo:hi]
        ef = ef[np.isfinite(ef)]
        if ef.shape[0] < min_form_obs:
            continue
        std = float(np.std(ef, ddof=1))
        if not np.isfinite(std) or std <= _STD_EPS:
            continue  # degenerate (exactly-collinear name), excluded not guessed
        out[j] = float(np.sum(ef)) / std
    return out
