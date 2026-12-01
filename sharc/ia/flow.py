"""Small conditional normalizing flow for a scalar target: p(y | c).

    z = S_L( ... S_1( (y - mu(c)) / sigma(c) ; c ) ... ; c ),   z ~ N(0, 1)

A conditional affine layer followed by monotonic rational-quadratic splines
(Durkan et al., 2019, "Neural Spline Flows") with identity tails outside [-B, B].
All parameters come from one MLP that reads the conditioning vector c. The density
is exact, training is maximum likelihood and sampling is the analytic inverse.
"""
import math

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

_MIN_BIN = 1e-3
_MIN_DERIV = 1e-3


def rq_spline(x, w_un, h_un, d_un, bound, inverse):
    """Monotonic rational-quadratic spline on [-bound, bound], identity outside.

    Returns the transformed values and log|dy/dx| (of the direction applied).
    """
    n_bins = w_un.shape[-1]
    inside = (x >= -bound) & (x <= bound)
    y = x.clone()
    logdet = torch.zeros_like(x)
    if not inside.any():
        return y, logdet
    xi = x[inside]
    w_un, h_un, d_un = w_un[inside], h_un[inside], d_un[inside]

    def knots(un):
        p = F.softmax(un, -1)
        p = _MIN_BIN + (1 - _MIN_BIN * n_bins) * p
        c = F.pad(torch.cumsum(p, -1), (1, 0))
        c = 2 * bound * c - bound
        c[..., 0], c[..., -1] = -bound, bound
        return c, c[..., 1:] - c[..., :-1]

    cw, w = knots(w_un)
    ch, h = knots(h_un)
    d = _MIN_DERIV + F.softplus(d_un)
    d = F.pad(d, (1, 1), value=1.0)  # slope 1 at the ends: smooth join with the tails

    ref = ch if inverse else cw
    k = torch.searchsorted(ref[..., 1:-1].contiguous(), xi[..., None]).squeeze(-1)

    def pick(t):
        return t.gather(-1, k[..., None]).squeeze(-1)

    cw_k, w_k, ch_k, h_k = pick(cw), pick(w), pick(ch), pick(h)
    d_k, d_k1 = pick(d[..., :-1]), pick(d[..., 1:])
    delta = h_k / w_k

    if inverse:
        dy = xi - ch_k
        s = d_k1 + d_k - 2 * delta
        a = h_k * (delta - d_k) + dy * s
        b = h_k * d_k - dy * s
        c = -delta * dy
        disc = (b.pow(2) - 4 * a * c).clamp_min(0)
        theta = (2 * c) / (-b - disc.sqrt())
        out = theta * w_k + cw_k
    else:
        theta = (xi - cw_k) / w_k
        out = ch_k + h_k * (delta * theta.pow(2) + d_k * theta * (1 - theta)) / (
            delta + (d_k + d_k1 - 2 * delta) * theta * (1 - theta))

    t1 = theta * (1 - theta)
    den = delta + (d_k + d_k1 - 2 * delta) * t1
    dnum = delta.pow(2) * (d_k1 * theta.pow(2) + 2 * delta * t1 + d_k * (1 - theta).pow(2))
    ld = torch.log(dnum) - 2 * torch.log(den)
    y[inside] = out
    logdet[inside] = -ld if inverse else ld
    return y, logdet


class ConditionalFlow(nn.Module):
    """Affine + spline flow for a scalar, conditioned on an n_cond vector."""

    def __init__(self, n_cond, hidden=64, n_splines=2, n_bins=8, bound=4.0):
        super().__init__()
        self.n_splines, self.n_bins, self.bound = n_splines, n_bins, bound
        n_out = 2 + n_splines * (3 * n_bins - 1)
        self.net = nn.Sequential(
            nn.Linear(n_cond, hidden), nn.SiLU(),
            nn.Linear(hidden, hidden), nn.SiLU(),
            nn.Linear(hidden, n_out),
        )
        nn.init.zeros_(self.net[-1].weight)  # starts as the standard normal
        nn.init.zeros_(self.net[-1].bias)

    def _params(self, c):
        p = self.net(c)
        mu, log_s = p[:, 0], p[:, 1].clamp(-5, 3)
        rest = p[:, 2:].view(-1, self.n_splines, 3 * self.n_bins - 1)
        return mu, log_s, rest

    def _split(self, r):
        k = self.n_bins
        return r[:, :k], r[:, k:2 * k], r[:, 2 * k:]

    def _forward(self, y, c):
        mu, log_s, sp = self._params(c)
        z = (y - mu) * torch.exp(-log_s)
        ld = -log_s
        for i in range(self.n_splines):
            z, l_i = rq_spline(z, *self._split(sp[:, i]), self.bound, inverse=False)
            ld = ld + l_i
        return z, ld

    def log_prob(self, y, c):
        z, ld = self._forward(y, c)
        return -0.5 * z.pow(2) - 0.5 * math.log(2 * math.pi) + ld

    def cdf(self, y, c):
        z, _ = self._forward(y, c)
        return 0.5 * (1 + torch.erf(z / math.sqrt(2)))

    @torch.no_grad()
    def sample(self, c, generator=None):
        mu, log_s, sp = self._params(c)
        z = torch.randn(c.shape[0], generator=generator)
        for i in reversed(range(self.n_splines)):
            z, _ = rq_spline(z, *self._split(sp[:, i]), self.bound, inverse=True)
        return z * torch.exp(log_s) + mu


class EnsembleFlow(nn.Module):
    """Equal-weight mixture of flows trained with different seeds.

    Each draw comes from one member picked at random, so the members' small
    independent errors in the mean level average out; the density is the mixture.
    """

    def __init__(self, members):
        super().__init__()
        self.members = nn.ModuleList(members)

    def log_prob(self, y, c):
        lp = torch.stack([m.log_prob(y, c) for m in self.members])
        return torch.logsumexp(lp, 0) - math.log(len(self.members))

    def cdf(self, y, c):
        return torch.stack([m.cdf(y, c) for m in self.members]).mean(0)

    @torch.no_grad()
    def sample(self, c, generator=None):
        if len(self.members) == 1:
            return self.members[0].sample(c, generator)
        pick = torch.randint(len(self.members), (c.shape[0],), generator=generator)
        out = torch.empty(c.shape[0])
        for i, m in enumerate(self.members):
            sel = pick == i
            if sel.any():
                out[sel] = m.sample(c[sel], generator)
        return out


class Standardizer:
    """Standardizes the features (dropping constant ones) and the target."""

    def __init__(self, features: np.ndarray, target: np.ndarray):
        mean = features.mean(0)
        std = features.std(0)
        self.keep = std > 1e-9 * np.maximum(1.0, np.abs(mean))
        self.mean, self.std = mean[self.keep], std[self.keep]
        self.y_mean, self.y_std = float(target.mean()), float(max(target.std(), 1e-6))

    @property
    def n_features(self):
        return int(self.keep.sum())

    def cond(self, features: np.ndarray) -> torch.Tensor:
        c = (features[:, self.keep] - self.mean) / self.std
        return torch.as_tensor(c, dtype=torch.float32)

    def y(self, target: np.ndarray) -> torch.Tensor:
        return torch.as_tensor((target - self.y_mean) / self.y_std, dtype=torch.float32)

    def target(self, y: torch.Tensor) -> np.ndarray:
        return y.numpy().astype(np.float64) * self.y_std + self.y_mean

    @classmethod
    def from_state(cls, state):
        obj = cls.__new__(cls)
        obj.keep = np.asarray(state["keep"], dtype=bool)
        obj.mean = np.asarray(state["mean"], dtype=np.float64)
        obj.std = np.asarray(state["std"], dtype=np.float64)
        obj.y_mean, obj.y_std = float(state["y_mean"]), float(state["y_std"])
        return obj

    def state(self):
        return {"keep": self.keep.tolist(), "mean": self.mean.tolist(), "std": self.std.tolist(),
                "y_mean": self.y_mean, "y_std": self.y_std}


def train_flow(flow, c_fit, y_fit, c_val, y_val, *, max_epochs, patience, batch_size,
               learning_rate, seed):
    """Maximum likelihood with Adam, plateau LR decay and early stopping on validation.

    Returns the validation negative log-likelihood per epoch; the flow ends with the
    weights of the best epoch.
    """
    torch.manual_seed(seed)
    opt = torch.optim.Adam(flow.parameters(), lr=learning_rate)
    sched = torch.optim.lr_scheduler.ReduceLROnPlateau(opt, factor=0.5, patience=4)
    best, best_state, stale, history = np.inf, None, 0, []
    n = len(y_fit)
    for _ in range(max_epochs):
        flow.train()
        perm = torch.randperm(n)
        for i in range(0, n, batch_size):
            idx = perm[i:i + batch_size]
            loss = -flow.log_prob(y_fit[idx], c_fit[idx]).mean()
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(flow.parameters(), 5.0)
            opt.step()
        flow.eval()
        with torch.no_grad():
            nll = float(-flow.log_prob(y_val, c_val).mean())
        sched.step(nll)
        history.append(nll)
        if nll < best - 1e-4:
            best, stale = nll, 0
            best_state = {k: v.clone() for k, v in flow.state_dict().items()}
        else:
            stale += 1
            if stale >= patience:
                break
    if best_state is not None:
        flow.load_state_dict(best_state)
    return history
