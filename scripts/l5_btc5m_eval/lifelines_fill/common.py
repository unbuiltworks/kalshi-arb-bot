"""Shared loading, time variants, buckets and window-clustered bootstrap for the BTC5m lifelines fill study."""
import os, sys
import numpy as np
import pandas as pd

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import attempts as AT  # noqa: E402

EV_CODE = {'FILL': 1, 'CANCEL_POLICY': 2, 'EXPIRY_UNFILLED': 3, 'REJECT': 4}
HORIZONS = (1, 3, 5, 10, 30, 60, 120, 270)


def load(path=None):
    p = path or os.path.join(AT.OUT, 'attempts.csv.gz')
    if not os.path.exists(p):
        A, R, _V, _W, _S = AT.build_all()
        AT.write(A, R, os.path.dirname(p))
    return prep(pd.read_csv(p))


def prep(df):
    df = df.copy()
    for c in ('current_build', 'taker', 'flat', 'labelled', 'late_fill', 'crosses_own_ask'):
        if c in df:
            df[c] = df[c].astype(str).str.lower().isin(['true', '1'])
    df['ev'] = df['outcome'].map(lambda o: 1 if str(o).startswith('FILL') else EV_CODE.get(o, 0)).astype(int)
    df['d_bucket'] = df['d_ticks'].map(d_bucket)
    df['qa_bucket'] = [qa_bucket(d, s) for d, s in zip(df['d_ticks'], df['own_touch_size'])]
    df['trem_bucket'] = df['t_remaining'].map(lambda t: '>180s' if t > 180 else ('90-180s' if t > 90 else '<=90s'))
    return add_times(df)


def d_bucket(d):
    if d is None or (isinstance(d, float) and np.isnan(d)):
        return 'NOBOOK'
    return 'IMPROVE' if d < 0 else ('TOUCH' if d == 0 else ('B1_4' if d <= 4 else 'B5+'))


def qa_bucket(d, s):
    if d is None or (isinstance(d, float) and np.isnan(d)):
        return 'NOBOOK'
    if d < 0:
        return 'Q0_IMPROVE'
    if d > 0:
        return 'BEHIND_UNKNOWN'
    if s is None or np.isnan(s):
        return 'NOBOOK'
    return 'Q<100' if s < 100 else ('Q100-500' if s < 500 else ('Q500-2000' if s < 2000 else 'Q>=2000'))


def add_times(df, seed=7):
    """Tie-handling variants of the event time (all in seconds after the placing STEP):
    t_rep  STEP-report time (fills on the ~5.5 s decision grid; heavy ties)
    t_mid  fills at the midpoint of (previous STEP, report STEP]; venue time where the per-order report has it
    t_jit  fills uniform in the interval (seeded, deterministic)
    others are exact on the decision clock (cancel STEP, cutoff) or venue (reject)."""
    rng = np.random.default_rng(seed)
    fill = df['ev'] == 1
    lo, hi = df['t_event_lo'].fillna(df['t_event']), df['t_event']
    df['t_rep'] = df['t_event']
    mid = np.where(df['t_event_venue'].notna() & fill, df['t_event_venue'], (lo + hi) / 2)
    df['t_mid'] = np.where(fill, mid, df['t_event'])
    jit = lo + (hi - lo) * rng.uniform(size=len(df))
    df['t_jit'] = np.where(fill, jit, df['t_event'])
    for c in ('t_rep', 't_mid', 't_jit'):
        df[c] = df[c].clip(lower=0.01)
    return df


def empirical_cif(T, E, horizons=HORIZONS, codes=(1, 2, 3, 4)):
    """No attempt is censored (each ends in fill / cancel / expiry / reject), so the Aalen-Johansen estimate
    equals the empirical cumulative incidence: CIF_k(h) = P(T <= h, cause k)."""
    T, E = np.asarray(T, float), np.asarray(E, int)
    n = len(T)
    return {k: [float(((E == k) & (T <= h)).sum() / n) if n else np.nan for h in horizons] for k in codes}


def boot_windows(df, stat, B=500, seed=11):
    """window-clustered bootstrap: resample windows with replacement; stat(sub_df) -> 1-D array."""
    rng = np.random.default_rng(seed)
    groups = {s: g for s, g in df.groupby('slug')}
    keys = list(groups)
    out = []
    for _ in range(B):
        pick = rng.integers(0, len(keys), len(keys))
        sub = pd.concat([groups[keys[i]] for i in pick], ignore_index=True)
        out.append(np.asarray(stat(sub), float))
    out = np.array(out)
    return np.nanpercentile(out, 2.5, axis=0), np.nanpercentile(out, 97.5, axis=0)


def ratio_boot(per_win, keys, B=2000, seed=11):
    """per_win {slug: (num, den)} -> ratio, lo, hi (window-clustered bootstrap over keys)."""
    rng = np.random.default_rng(seed)
    num = np.array([per_win.get(k, (0.0, 0.0))[0] for k in keys])
    den = np.array([per_win.get(k, (0.0, 0.0))[1] for k in keys])
    r = num.sum() / den.sum() if den.sum() else np.nan
    bs = []
    for _ in range(B):
        i = rng.integers(0, len(keys), len(keys))
        d = den[i].sum()
        bs.append(num[i].sum() / d if d else np.nan)
    return r, np.nanpercentile(bs, 2.5), np.nanpercentile(bs, 97.5)
