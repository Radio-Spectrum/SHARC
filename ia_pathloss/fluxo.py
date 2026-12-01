"""Normalizing flow condicional pequeno para p(path loss | x, y).

O alvo e 1-D (path loss em dB), entao o fluxo e uma composicao de bijecoes monotonas
cujos parametros saem de uma rede MLP que recebe a posicao:

    z = RQS_2( RQS_1( (PL_norm - mu(c)) / sigma(c) ; c ) ; c ),   z ~ N(0, 1)

  - afim condicional: captura a tendencia com a distancia e a dispersao media;
  - RQS = spline racional-quadratica monotona (Durkan et al., 2019, "Neural Spline Flows"),
    com caudas lineares (identidade) fora de [-B, B]: captura assimetria e multimodalidade
    (ex.: mistura LOS/NLOS do UMa/UMi, clutter do P.2108).

A densidade e exata (log p = log N(z) + log|dz/dy|), o treino e por maxima verossimilhanca
e a amostragem e a inversa analitica.
"""
import math

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

_MIN_BIN = 1e-3
_MIN_DERIV = 1e-3


def _rqs(x, w_un, h_un, d_un, B, inverse):
    """Spline racional-quadratica monotona em [-B, B]; identidade fora."""
    K = w_un.shape[-1]
    dentro = (x >= -B) & (x <= B)
    y = x.clone()
    logdet = torch.zeros_like(x)
    if not dentro.any():
        return y, logdet
    xi = x[dentro]
    w_un, h_un, d_un = w_un[dentro], h_un[dentro], d_un[dentro]

    def _cum(un):
        p = F.softmax(un, -1)
        p = _MIN_BIN + (1 - _MIN_BIN * K) * p
        c = F.pad(torch.cumsum(p, -1), (1, 0))
        c = 2 * B * c - B
        c[..., 0], c[..., -1] = -B, B
        return c, c[..., 1:] - c[..., :-1]

    cw, w = _cum(w_un)
    ch, h = _cum(h_un)
    d = _MIN_DERIV + F.softplus(d_un)
    d = F.pad(d, (1, 1), value=1.0)  # derivada 1 nas bordas: emenda suave com as caudas

    ref = ch if inverse else cw
    k = torch.searchsorted(ref[..., 1:-1].contiguous(), xi[..., None]).squeeze(-1)
    g = lambda t: t.gather(-1, k[..., None]).squeeze(-1)  # noqa: E731
    cw_k, w_k, ch_k, h_k = g(cw), g(w), g(ch), g(h)
    d_k = g(d[..., :-1])
    d_k1 = g(d[..., 1:])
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
    y[dentro] = out
    logdet[dentro] = -ld if inverse else ld
    return y, logdet


class FluxoCondicional(nn.Module):
    def __init__(self, n_cond=3, oculta=64, n_splines=2, n_bins=8, B=4.0):
        super().__init__()
        self.n_splines, self.K, self.B = n_splines, n_bins, B
        n_out = 2 + n_splines * (3 * n_bins - 1)
        self.rede = nn.Sequential(
            nn.Linear(n_cond, oculta), nn.SiLU(),
            nn.Linear(oculta, oculta), nn.SiLU(),
            nn.Linear(oculta, n_out),
        )
        nn.init.zeros_(self.rede[-1].weight)  # comeca como N(0,1) padronizado
        nn.init.zeros_(self.rede[-1].bias)

    def _params(self, c):
        p = self.rede(c)
        mu, log_s = p[:, 0], p[:, 1].clamp(-5, 3)
        resto = p[:, 2:].view(-1, self.n_splines, 3 * self.K - 1)
        return mu, log_s, resto

    def _split(self, r):
        K = self.K
        return r[:, :K], r[:, K:2 * K], r[:, 2 * K:]

    def log_prob(self, y, c):
        mu, log_s, sp = self._params(c)
        z = (y - mu) * torch.exp(-log_s)
        ld = -log_s
        for i in range(self.n_splines):
            z, l = _rqs(z, *self._split(sp[:, i]), self.B, inverse=False)
            ld = ld + l
        return -0.5 * z.pow(2) - 0.5 * math.log(2 * math.pi) + ld

    def cdf(self, y, c):
        """F(y | c) = Phi(z(y)) — usado no teste de calibracao (PIT)."""
        mu, log_s, sp = self._params(c)
        z = (y - mu) * torch.exp(-log_s)
        for i in range(self.n_splines):
            z, _ = _rqs(z, *self._split(sp[:, i]), self.B, inverse=False)
        return 0.5 * (1 + torch.erf(z / math.sqrt(2)))

    @torch.no_grad()
    def amostrar(self, c, gerador=None):
        mu, log_s, sp = self._params(c)
        z = torch.randn(c.shape[0], generator=gerador)
        for i in reversed(range(self.n_splines)):
            z, _ = _rqs(z, *self._split(sp[:, i]), self.B, inverse=True)
        return z * torch.exp(log_s) + mu


class Normalizador:
    """Transforma (dx, dy) em entradas da rede e padroniza o path loss."""

    def __init__(self, dx, dy, pl):
        d = np.hypot(dx, dy)
        self.escala = float(np.percentile(d, 99))
        ld = np.log10(np.maximum(d, 1.0))
        self.ld_mu, self.ld_sd = float(ld.mean()), float(ld.std())
        self.pl_mu, self.pl_sd = float(pl.mean()), float(pl.std())

    def cond(self, dx, dy):
        d = np.hypot(dx, dy)
        ld = (np.log10(np.maximum(d, 1.0)) - self.ld_mu) / self.ld_sd
        c = np.stack([dx / self.escala, dy / self.escala, ld], 1)
        return torch.as_tensor(c, dtype=torch.float32)

    def y(self, pl):
        return torch.as_tensor((pl - self.pl_mu) / self.pl_sd, dtype=torch.float32)

    def pl(self, y):
        return y.numpy() * self.pl_sd + self.pl_mu
