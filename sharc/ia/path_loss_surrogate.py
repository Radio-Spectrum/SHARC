"""AI path loss mode: learn the path loss on the first snapshots, draw it on the rest.

How it plugs into a Simulation (see ``IaPathLoss.install``):

* each selected propagation model (``propagation_imt``, ``propagation_system``) gets its
  ``get_path_loss`` wrapped. The wrapper is transparent for every other attribute, so
  the simulation still sees the original object;
* ``Simulation.snapshot`` is wrapped so the manager knows the snapshot number and seed;
* ``Simulation.finalize`` is wrapped to write ``ia_path_loss_report.json`` (and the
  trained models) next to the results.

Phases of each wrapped model:

1. ``collect`` (snapshots 1..train_snapshots): the real model runs; for every valid path
   the geometry features and the returned loss are stored (subsampled to a budget).
2. at the start of snapshot train_snapshots + 1, a conditional normalizing flow
   p(loss | features) is trained on the first snapshots and checked on the last
   ``validation_fraction`` of them (Wasserstein-1 and percentile errors). If it
   passes, the mode becomes ``ai``; otherwise ``real`` (the run goes on unchanged).
3. ``ai``: the loss of every valid path is drawn from the flow, given the path's
   features, with a generator seeded by the snapshot seed (reproducible runs).

A model is left untouched (mode ``real``) when its output is not an array shaped like
the path (for example HDFSS, which returns several arrays).
"""
import json
import logging
import math
import os
import time
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

PERCENTILES = (0.1, 1, 5, 50, 95, 99, 99.9)
GATE_PERCENTILES = (1, 5, 50, 95, 99)


def _w1_equal(a, b):
    """Wasserstein-1 between two samples of the same size [same unit as the samples]."""
    return float(np.mean(np.abs(np.sort(a) - np.sort(b))))


def compare(generated: np.ndarray, reference: np.ndarray) -> dict:
    """Distances between two samples of the same size (same paths)."""
    pg, pr = np.percentile(generated, PERCENTILES), np.percentile(reference, PERCENTILES)
    srt_g, srt_r = np.sort(generated), np.sort(reference)
    grid = np.concatenate([srt_g, srt_r])
    ks = np.max(np.abs(np.searchsorted(srt_g, grid, side="right") / len(srt_g)
                       - np.searchsorted(srt_r, grid, side="right") / len(srt_r)))
    out = {"n": int(len(reference)), "w1_db": _w1_equal(generated, reference), "ks": float(ks),
           "mean_error_db": float(generated.mean() - reference.mean())}
    for p, g, r in zip(PERCENTILES, pg, pr):
        out[f"p{p:g}_error_db"] = float(g - r)
    return out


class BiasCorrection:
    """Per-band correction of the mean level, fitted on held-out snapshots.

    Flows trained by maximum likelihood can end with a small shift of the mean level
    (tenths of a dB) that the likelihood barely sees and that all seeds share. The
    correction is the mean of (real - generated) in bands of the first feature
    (log10 of the 3D distance), from several draws on calibration paths.
    """

    def __init__(self, edges, shift):
        self.edges, self.shift = np.asarray(edges), np.asarray(shift)

    @classmethod
    def fit(cls, flow, std, X, y, n_bands=10, draws=4, seed=0, min_per_band=20000):
        """Bands with at least min_per_band paths each (a single band below that):
        with a spread of ~13 dB, 20 000 paths give a standard error of ~0.1 dB."""
        import torch
        n_bands = int(max(1, min(n_bands, len(y) // min_per_band)))
        g = torch.Generator().manual_seed(seed)
        c = std.cond(X)
        gen = np.mean([std.target(flow.sample(c, g)) for _ in range(draws)], axis=0)
        key = X[:, 0]
        edges = np.unique(np.quantile(key, np.linspace(0, 1, n_bands + 1)))
        band = np.clip(np.searchsorted(edges, key, side="right") - 1, 0, len(edges) - 2)
        shift = []
        for b in range(len(edges) - 1):
            diff = (y - gen)[band == b]
            m = float(diff.mean()) if len(diff) else 0.0
            se = float(diff.std() / np.sqrt(max(1, len(diff)))) if len(diff) > 1 else np.inf
            # only shifts the calibration set can tell apart from its own noise
            shift.append(m if abs(m) > 2 * se else 0.0)
        return cls(edges, np.array(shift))

    def __call__(self, X, values):
        band = np.clip(np.searchsorted(self.edges, X[:, 0], side="right") - 1, 0, len(self.shift) - 1)
        return values + self.shift[band]

    def state(self):
        return {"edges": self.edges.tolist(), "shift": self.shift.tolist()}


def _wrap_around_distances(path, params):
    """2D and 3D distances as the UMa/UMi models compute them (wrap-around included)."""
    a, b = path.sta_a, path.sta_b
    topo = params.imt.topology
    wrap = False
    if topo.type == "MACROCELL":
        wrap = topo.macrocell.wrap_around and topo.macrocell.num_clusters == 1
    elif topo.type == "HOTSPOT":
        wrap = topo.hotspot.wrap_around and topo.hotspot.num_clusters == 1
    if wrap and a.is_imt_station() and b.is_imt_station() \
            and not (a.geom.uses_local_coords or b.geom.uses_local_coords):
        d2, d3, _, _ = a.geom.get_global_dist_angles_wrap_around(b.geom)
        return d2, d3
    return a.geom.get_local_distance_to(b.geom), a.geom.get_3d_distance_to(b.geom)


def fourier_features(x_km, y_km, periods_km, tag):
    """sin/cos of the position along 4 directions, for each period (spatial resolution).

    Lets a small network represent losses that change with the place (terrain), as
    in random Fourier features / positional encodings.
    """
    names, feats = [], []
    dirs = {"x": x_km, "y": y_km, "xy": (x_km + y_km) / np.sqrt(2), "x-y": (x_km - y_km) / np.sqrt(2)}
    for p in periods_km:
        for dn, a in dirs.items():
            names += [f"sin_{dn}_{tag}_{p:g}km", f"cos_{dn}_{tag}_{p:g}km"]
            feats += [np.sin(2 * np.pi * a / p), np.cos(2 * np.pi * a / p)]
    return names, feats


def parse_periods(text):
    """'48, 24, 12, 6' -> [48.0, 24.0, 12.0, 6.0] (empty string -> [])."""
    return [float(v) for v in str(text).replace(";", ",").split(",") if v.strip()]


def path_features(path, params, sta_a_gains, sta_b_gains, use_gains, absolute, periods_km=()):
    """Features of every (station a, station b) pair, each shaped (n_a, n_b[, k]).

    Returns (names, list of arrays). Gains, when used, may carry a beam axis.
    """
    a, b = path.sta_a, path.sta_b
    n_a, n_b = a.num_stations, b.num_stations
    d2, d3 = _wrap_around_distances(path, params)
    d2 = np.asarray(d2, dtype=np.float64).reshape(n_a, n_b)
    d3 = np.asarray(d3, dtype=np.float64).reshape(n_a, n_b)
    elev = np.asarray(b.geom.get_local_elevation(a.geom), dtype=np.float64).T.reshape(n_a, n_b)
    ones = np.ones((n_a, n_b))
    names = ["log10_d3d", "log10_d2d", "elevation_deg", "height_a", "height_b",
             "indoor_a", "indoor_b"]
    feats = [
        np.log10(np.maximum(d3, 1e-3)),
        np.log10(np.maximum(d2, 1e-3)),
        elev,
        ones * np.asarray(a.geom.z_local, dtype=np.float64)[:, None],
        ones * np.asarray(b.geom.z_local, dtype=np.float64)[None, :],
        ones * np.asarray(a.indoor, dtype=np.float64)[:, None],
        ones * np.asarray(b.indoor, dtype=np.float64)[None, :],
    ]
    if absolute:
        names += ["x_a", "y_a", "x_b", "y_b"]
        xa = ones * np.asarray(a.geom.x_global, dtype=np.float64)[:, None]
        ya = ones * np.asarray(a.geom.y_global, dtype=np.float64)[:, None]
        xb = ones * np.asarray(b.geom.x_global, dtype=np.float64)[None, :]
        yb = ones * np.asarray(b.geom.y_global, dtype=np.float64)[None, :]
        feats += [xa, ya, xb, yb]
        for tag, (xs, ys) in (("a", (xa, ya)), ("b", (xb, yb))):
            n_f, f_f = fourier_features(xs / 1e3, ys / 1e3, periods_km, tag)
            names += n_f
            feats += f_f
    if use_gains and sta_a_gains is not None and sta_b_gains is not None:
        names += ["gain_a", "gain_b"]
        feats += [np.asarray(sta_a_gains, dtype=np.float64),
                  np.swapaxes(np.asarray(sta_b_gains, dtype=np.float64), 0, 1)]
    return names, feats


def _stack(feats, shape):
    """Broadcast every feature to the output shape and stack them on a last axis."""
    out = []
    for f in feats:
        if f.ndim == 2 and len(shape) == 3:
            f = f[:, :, None]
        elif f.ndim == 3 and len(shape) == 2:
            f = f.mean(axis=2)  # per-beam gains, per-path loss
        out.append(np.broadcast_to(f, shape))
    return np.stack(out, axis=-1)


class _ModelWrapper:
    """Wraps the get_path_loss of one propagation model."""

    def __init__(self, manager, name, propagation, index):
        self.manager, self.name, self.prop, self.index = manager, name, propagation, index
        self.real_get_path_loss = propagation.get_path_loss
        propagation.get_path_loss = self.get_path_loss
        self.mode = "collect"
        self.reason = ""
        self.feature_names = None
        self.out_ndim = None
        self.out_k = None
        self.x, self.y, self.snap = [], [], []
        self.flow = None
        self.standardizer = None
        self.validation = None
        self.audit_gen, self.audit_ref = [], []
        self.t_real, self.n_real = 0.0, 0
        self.t_ai, self.n_ai = 0.0, 0
        self.t_train = 0.0
        self.t_feat, self.n_feat, self.n_paths_per_call = 0.0, 0, 0.0
        self.ai_time_estimate = None
        self.pretrained_from = None
        self.bias = None
        self.epochs = 0
        self.n_train_samples = 0
        self.calls_in_snapshot = 0
        self.rng = np.random.default_rng(manager.cfg.seed + 1009 * index)

    # ------------------------------------------------------------------ calls
    def get_path_loss(self, *args, **kwargs):
        from sharc.propagation.propagation_path import PropagationPath
        if len(args) < 3 or not isinstance(args[2], PropagationPath):
            return self.real_get_path_loss(*args, **kwargs)
        params, _, path = args[:3]
        sta_a_gains = args[3] if len(args) > 3 else kwargs.get("station_a_gains", kwargs.get("sta_a_gains"))
        sta_b_gains = args[4] if len(args) > 4 else kwargs.get("station_b_gains", kwargs.get("sta_b_gains"))
        self.calls_in_snapshot += 1

        if self.mode == "ai":
            t0 = time.perf_counter()
            out = self._generate(params, path, sta_a_gains, sta_b_gains)
            self.t_ai += time.perf_counter() - t0
            self.n_ai += 1
            if self.manager.audit_now():
                real = self.real_get_path_loss(*args, **kwargs)
                ok = path.mask if real.ndim == 2 else np.broadcast_to(path.mask[:, :, None], real.shape)
                ok = ok & np.isfinite(real) & np.isfinite(out)
                self.audit_gen.append(out[ok].astype(np.float32))
                self.audit_ref.append(real[ok].astype(np.float32))
            return out

        t0 = time.perf_counter()
        out = self.real_get_path_loss(*args, **kwargs)
        self.t_real += time.perf_counter() - t0
        self.n_real += 1
        if self.mode == "collect":
            try:
                self._collect(out, params, path, sta_a_gains, sta_b_gains)
            except Exception as exc:  # never break the simulation because of the AI
                self._give_up(f"could not collect training data: {exc!r}")
        return out

    def _give_up(self, reason):
        self.mode, self.reason = "real", reason
        self.x, self.y, self.snap = [], [], []
        self.manager.say(f"AI path loss [{self.name}]: keeping the real model ({reason})")

    def _features(self, params, path, sta_a_gains, sta_b_gains, shape):
        names, feats = path_features(
            path, params, sta_a_gains, sta_b_gains,
            use_gains=getattr(self.prop, "needs_antenna_gains", False),
            absolute=self.manager.cfg.absolute_position,
            periods_km=self.manager.periods_km,
        )
        return names, _stack(feats, shape)

    def _collect(self, out, params, path, sta_a_gains, sta_b_gains):
        orig = (path.sta_a.num_stations, path.sta_b.num_stations)
        if not isinstance(out, np.ndarray) or out.ndim not in (2, 3) or out.shape[:2] != orig:
            self._give_up(f"its output ({type(out).__name__}) is not an array shaped like the paths")
            return
        self.out_ndim = out.ndim
        self.out_k = out.shape[2] if out.ndim == 3 else None
        t0 = time.perf_counter()
        names, X = self._features(params, path, sta_a_gains, sta_b_gains, out.shape)
        self.t_feat += time.perf_counter() - t0
        self.n_feat += 1
        if self.feature_names is None:
            self.feature_names = names
        elif names != self.feature_names:
            self._give_up("the features changed between snapshots")
            return
        mask = path.mask if out.ndim == 2 else np.broadcast_to(path.mask[:, :, None], out.shape)
        self.n_paths_per_call += (int(mask.sum()) - self.n_paths_per_call) / self.n_feat  # running mean
        ok = mask & np.isfinite(out)
        X, y = X[ok], out[ok]
        cap = self.manager.samples_per_snapshot
        if len(y) > cap:
            sel = self.rng.choice(len(y), cap, replace=False)
            X, y = X[sel], y[sel]
        self.x.append(X.astype(np.float64))
        self.y.append(y.astype(np.float64))
        self.snap.append(np.full(len(y), self.manager.snapshot, np.int32))

    def _generate(self, params, path, sta_a_gains, sta_b_gains):
        import torch
        n_a, n_b = path.sta_a.num_stations, path.sta_b.num_stations
        if self.out_ndim == 3:
            k = sta_a_gains.shape[2] if sta_a_gains is not None and np.ndim(sta_a_gains) == 3 else self.out_k
            shape = (n_a, n_b, k)
            mask = np.broadcast_to(path.mask[:, :, None], shape)
        else:
            shape = (n_a, n_b)
            mask = path.mask
        names, X = self._features(params, path, sta_a_gains, sta_b_gains, shape)
        if names != self.feature_names:
            raise RuntimeError(f"AI path loss [{self.name}]: features changed after training")
        out = np.full(shape, np.nan)
        if mask.any():
            gen = torch.Generator().manual_seed(self.manager.draw_seed(self.index, self.calls_in_snapshot))
            y = self.flow.sample(self.standardizer.cond(X[mask]), gen)
            out[mask] = self._apply_bias(X[mask], self.standardizer.target(y))
        return out

    def _apply_bias(self, X, values):
        return values if self.bias is None else self.bias(X, values)

    def _draw(self, X, generator):
        """One draw of the loss for each row of features (bias correction included)."""
        return self._apply_bias(X, self.standardizer.target(self.flow.sample(self.standardizer.cond(X), generator)))

    # --------------------------------------------------------------- training
    def train(self):
        import torch
        from sharc.ia.flow import ConditionalFlow, EnsembleFlow, Standardizer, train_flow

        if self.mode != "collect":
            return
        if not self.y:
            self._give_up("no path loss was collected")
            return
        cfg = self.manager.cfg
        X, y, snap = np.concatenate(self.x), np.concatenate(self.y), np.concatenate(self.snap)
        self.x, self.y, self.snap = [], [], []
        if cfg.pretrained_dir:
            # check a model trained in an earlier run on every collected snapshot
            first_val = 1
            val = np.ones(len(y), dtype=bool)
            model_file = Path(cfg.pretrained_dir) / f"ia_path_loss_{self.name}.pt"
            if not model_file.exists():
                self._give_up(f"no pretrained model {model_file}")
                return
            saved = torch.load(model_file, weights_only=False)
            if saved["features"] != self.feature_names:
                self._give_up(f"the pretrained model uses other features ({saved['features']})")
                return
            std = self.standardizer = Standardizer.from_state(saved["standardizer"])
            conf = saved["config"]

            def member():
                return ConditionalFlow(std.n_features, hidden=conf["hidden_units"],
                                       n_splines=conf["spline_layers"], n_bins=conf["spline_bins"])
            if "ensemble_size" in conf:
                self.flow = EnsembleFlow([member() for _ in range(conf["ensemble_size"])])
                self.flow.load_state_dict(saved["state_dict"])
            else:  # saved before ensembles existed: a single flow
                single = member()
                single.load_state_dict(saved["state_dict"])
                self.flow = EnsembleFlow([single])
            self.flow.eval()
            self.pretrained_from = str(model_file)
            if saved.get("bias_correction"):
                b = saved["bias_correction"]
                self.bias = BiasCorrection(b["edges"], b["shift"])
            what = f"loaded {model_file}"
        else:
            first_val = self.manager.train_snapshots - max(1, math.ceil(cfg.validation_fraction * self.manager.train_snapshots)) + 1
            val = snap >= first_val
            fit = ~val
            if fit.sum() < 100 or val.sum() < 100:
                self._give_up(f"too few samples to train ({fit.sum()} train, {val.sum()} validation)")
                return
            self.standardizer = std = Standardizer(X[fit], y[fit])
            if std.n_features == 0:
                # the loss does not depend on any varying feature: a 1-feature constant input
                std.keep[0] = True
                std.mean, std.std = X[fit][:, :1].mean(0), np.ones(1)
            c_fit, y_fit, c_val, y_val = std.cond(X[fit]), std.y(y[fit]), std.cond(X[val]), std.y(y[val])
            members = []
            t0 = time.perf_counter()
            self.epochs = 0
            for m in range(cfg.ensemble_size):
                seed = cfg.seed + self.index + 1000 * m
                torch.manual_seed(seed)  # initial weights
                flow = ConditionalFlow(std.n_features, hidden=cfg.hidden_units,
                                       n_splines=cfg.spline_layers, n_bins=cfg.spline_bins)
                history = train_flow(
                    flow, c_fit, y_fit, c_val, y_val,
                    max_epochs=cfg.max_epochs, patience=cfg.patience, batch_size=cfg.batch_size,
                    learning_rate=cfg.learning_rate, seed=seed,
                )
                self.epochs += len(history)
                members.append(flow)
            self.flow = EnsembleFlow(members)
            self.t_train = time.perf_counter() - t0
            self.n_train_samples = int(fit.sum())
            what = (f"trained {cfg.ensemble_size} flow(s) on {self.n_train_samples} paths in "
                    f"{self.t_train:.0f} s ({self.epochs} epochs)")

        gen = torch.Generator().manual_seed(cfg.seed + 7919 * (self.index + 1))
        check = val
        if not cfg.pretrained_dir and cfg.bias_correction:
            # first half of the validation snapshots fits the correction of the mean
            # level, the second half checks the corrected model (an unbiased check)
            mid = first_val + (self.manager.train_snapshots - first_val + 1) // 2
            cal, check = val & (snap < mid), val & (snap >= mid)
            if cal.sum() >= 100 and check.sum() >= 100:
                self.bias = BiasCorrection.fit(self.flow, std, X[cal], y[cal], seed=cfg.seed + self.index)
            else:
                check = val
        y_val_gen = self._draw(X[check], gen)
        self.validation = compare(y_val_gen, y[check])
        if self.bias is not None:
            self.validation["bias_correction_db"] = self.bias.state()["shift"]
        # percentile errors are judged against the sampling noise of the check set:
        # tolerance = max_percentile_error_db + 2 standard errors of the difference of
        # two independent percentile estimates (bootstrap of the real losses)
        rng = np.random.default_rng(cfg.seed)
        y_chk = y[check]
        boot = np.array([np.percentile(rng.choice(y_chk, len(y_chk)), GATE_PERCENTILES) for _ in range(50)])
        se = boot.std(axis=0) * np.sqrt(2)
        excess = [abs(self.validation[f"p{p:g}_error_db"]) - 2 * s for p, s in zip(GATE_PERCENTILES, se)]
        worst = max(abs(self.validation[f"p{p:g}_error_db"]) for p in GATE_PERCENTILES)
        passed = self.validation["w1_db"] <= cfg.max_w1_db and max(excess) <= cfg.max_percentile_error_db
        self.validation.update({"max_gate_percentile_error_db": worst,
                                "percentile_noise_2se_db": dict(zip([f"p{p:g}" for p in GATE_PERCENTILES],
                                                                    (2 * se).round(3).tolist())),
                                "passed": bool(passed),
                                "validation_snapshots": [int(first_val), self.manager.train_snapshots]})
        msg = (f"AI path loss [{self.name}]: {what}; validation W1 = "
               f"{self.validation['w1_db']:.3f} dB, worst percentile error = {worst:.2f} dB")
        # AI time per call: features (measured while collecting) + one draw of a
        # typical call's size (best of 3)
        n_call = max(1, int(round(self.n_paths_per_call)))
        c_call = std.cond(np.resize(X[val], (n_call, X.shape[1])))
        t_draw = np.inf
        for _ in range(3):
            t0 = time.perf_counter()
            self.flow.sample(c_call, gen)
            t_draw = min(t_draw, time.perf_counter() - t0)
        self.ai_time_estimate = self.t_feat / max(1, self.n_feat) + t_draw
        t_real = self.t_real / max(1, self.n_real)
        msg += f"; time per call: AI ~{1e3 * self.ai_time_estimate:.1f} ms, real {1e3 * t_real:.1f} ms"
        if not passed:
            self.mode, self.reason = "real", "failed the quality check"
            self.manager.say(msg + " -> failed the quality check, keeping the real model")
        elif cfg.only_if_faster and self.ai_time_estimate >= t_real:
            self.mode, self.reason = "real", "the AI would not be faster than the real model"
            self.manager.say(msg + " -> passed, but the AI is not faster: keeping the real model "
                             "(set only_if_faster: false to use it anyway)")
        else:
            self.mode = "ai"
            self.manager.say(msg + " -> using the AI from now on")

    # ----------------------------------------------------------------- report
    def report(self):
        r = {
            "mode": self.mode,
            "reason": self.reason,
            "propagation_model": type(self.prop).__name__,
            "features": self.feature_names,
            "used_features": (None if self.standardizer is None else
                              [n for n, k in zip(self.feature_names, self.standardizer.keep) if k]),
            "pretrained_from": self.pretrained_from,
            "train_samples": self.n_train_samples,
            "epochs": self.epochs,
            "train_time_s": self.t_train,
            "validation": self.validation,
            "real_calls": self.n_real,
            "real_time_per_call_s": self.t_real / self.n_real if self.n_real else None,
            "ai_time_per_call_estimate_s": self.ai_time_estimate,
            "ai_calls": self.n_ai,
            "ai_time_per_call_s": self.t_ai / self.n_ai if self.n_ai else None,
        }
        if self.n_real and self.n_ai:
            r["estimated_time_saved_s"] = self.n_ai * (self.t_real / self.n_real - self.t_ai / self.n_ai) - self.t_train
        if self.audit_ref:
            r["audit"] = compare(np.concatenate(self.audit_gen), np.concatenate(self.audit_ref))
        return r


class IaPathLoss:
    """Manager of the AI path loss mode of one Simulation."""

    def __init__(self, simulation, cfg):
        self.sim, self.cfg = simulation, cfg
        if cfg.pretrained_dir and not os.path.isabs(cfg.pretrained_dir):
            # relative to the parameter file, like the other paths of a scenario
            base = os.path.dirname(os.path.abspath(getattr(simulation, "parameters_filename", "") or "."))
            cfg.pretrained_dir = os.path.normpath(os.path.join(base, cfg.pretrained_dir))
        num = simulation.parameters.general.num_snapshots
        self.periods_km = parse_periods(cfg.position_fourier_periods_km) if cfg.absolute_position else []
        self.train_snapshots = int(cfg.train_snapshots)
        self.samples_per_snapshot = max(1, math.ceil(cfg.max_train_samples / self.train_snapshots))
        self.snapshot = 0
        self.seed = 0
        self.trained = False
        self.wrappers = []
        if self.train_snapshots >= num:
            self.say(f"AI path loss: train_snapshots ({self.train_snapshots}) >= num_snapshots "
                     f"({num}); every snapshot will use the real models")
        targets = []
        if cfg.apply_to in ("both", "imt"):
            targets.append(("imt", simulation.propagation_imt))
        if cfg.apply_to in ("both", "system") and simulation.propagation_system is not simulation.propagation_imt:
            targets.append(("system", simulation.propagation_system))
        for i, (name, prop) in enumerate(targets):
            self.wrappers.append(_ModelWrapper(self, name, prop, i))

        orig_snapshot, orig_finalize = simulation.snapshot, simulation.finalize

        def snapshot(*args, **kwargs):
            self.begin_snapshot(kwargs.get("snapshot_number"), kwargs.get("seed"))
            return orig_snapshot(*args, **kwargs)

        def finalize(*args, **kwargs):
            try:
                self.write_report()
            except Exception as exc:  # the report must not break the results
                logger.warning("AI path loss: could not write the report: %r", exc)
            return orig_finalize(*args, **kwargs)

        simulation.snapshot = snapshot
        simulation.finalize = finalize

    @staticmethod
    def install(simulation):
        """Turn the AI path loss mode on for this simulation, if enabled in the parameters."""
        cfg = getattr(simulation.parameters.general, "ia_path_loss", None)
        if cfg is None or not cfg.enabled:
            return None
        try:
            import torch  # noqa: F401
        except ImportError as exc:
            raise ImportError(
                "general.ia_path_loss.enabled needs PyTorch. Install the CPU build with: "
                "pip install torch --index-url https://download.pytorch.org/whl/cpu") from exc
        return IaPathLoss(simulation, cfg)

    def say(self, message):
        logger.info(message)

    def begin_snapshot(self, snapshot_number, seed):
        self.snapshot = int(snapshot_number) if snapshot_number is not None else self.snapshot + 1
        self.seed = int(seed) if seed is not None else self.snapshot
        for w in self.wrappers:
            w.calls_in_snapshot = 0
        if not self.trained and self.snapshot > self.train_snapshots:
            self.trained = True
            for w in self.wrappers:
                w.train()

    def audit_now(self):
        every = self.cfg.audit_every
        return every > 0 and (self.snapshot - self.train_snapshots) % every == 0

    def draw_seed(self, index, call):
        return (self.seed * 1_000_003 + 7919 * index + 104_729 * call) % (2 ** 62)

    def report(self):
        return {
            "train_snapshots": self.train_snapshots,
            "num_snapshots": int(self.sim.parameters.general.num_snapshots),
            "max_w1_db": self.cfg.max_w1_db,
            "max_percentile_error_db": self.cfg.max_percentile_error_db,
            "models": {w.name: w.report() for w in self.wrappers},
        }

    def write_report(self):
        out_dir = getattr(getattr(self.sim, "results", None), "output_directory", None)
        rep = self.report()
        for name, r in rep["models"].items():
            line = f"AI path loss [{name}]: mode {r['mode']}, {r['ai_calls']} AI calls, {r['real_calls']} real calls"
            if r.get("audit"):
                line += f"; audit W1 = {r['audit']['w1_db']:.3f} dB over {r['audit']['n']} paths"
            self.say(line)
        if out_dir is None:
            return
        out_dir = Path(out_dir)
        with open(out_dir / "ia_path_loss_report.json", "w") as f:
            json.dump(rep, f, indent=1)
        if self.cfg.save_models:
            import torch
            for w in self.wrappers:
                if w.flow is not None:
                    torch.save({"state_dict": w.flow.state_dict(), "standardizer": w.standardizer.state(),
                                "bias_correction": None if w.bias is None else w.bias.state(),
                                "features": w.feature_names, "config": {
                                    "hidden_units": w.flow.members[0].net[0].out_features,
                                    "spline_layers": w.flow.members[0].n_splines,
                                    "spline_bins": w.flow.members[0].n_bins,
                                    "ensemble_size": len(w.flow.members)}},
                               os.path.join(out_dir, f"ia_path_loss_{w.name}.pt"))
