# -*- coding: utf-8 -*-
"""Parameters of the AI path loss mode (general.ia_path_loss).

The simulation runs the first ``train_snapshots`` snapshots with the configured
propagation models, collecting the geometry of every path and the path loss the
model returned. It then trains a small conditional normalizing flow
p(path loss | geometry) for each propagation model (IMT and system), checks it on
held-out snapshots and, if it passes, uses it to draw the path loss of the
remaining snapshots. Everything else in the snapshot (antenna gains, interference
aggregation, SINR/INR, results) is computed as usual.
"""
from dataclasses import dataclass

from sharc.parameters.parameters_base import ParametersBase


@dataclass
class ParametersIaPathLoss(ParametersBase):
    """Dataclass with the parameters of the AI path loss mode."""
    section_name: str = "ia_path_loss"

    # Turn the AI path loss mode on
    enabled: bool = False
    # Snapshots simulated with the real propagation models and used for training.
    # The remaining snapshots get their path loss from the trained model.
    train_snapshots: int = 1000
    # Fraction of the training snapshots held out (the last ones) for early stopping
    # and for the quality check
    validation_fraction: float = 0.1
    # Folder with models trained in an earlier run (ia_path_loss_imt.pt,
    # ia_path_loss_system.pt, written next to its results). When set, nothing is
    # trained: the first train_snapshots run the real models only to check the loaded
    # models (same quality check), so a small value (e.g. 50) is enough.
    pretrained_dir: str = ""
    # Which propagation models are replaced: "both", "imt" or "system"
    apply_to: str = "both"
    # Upper bound on the number of training samples kept per propagation model. The
    # samples of each snapshot are subsampled uniformly to respect it.
    max_train_samples: int = 500000
    # Also give the model the absolute x, y of both stations (for terrain or
    # database scenarios, where the loss depends on where the path is, not only on
    # its length)
    absolute_position: bool = False
    # With absolute_position: periods [km] of the sin/cos encodings of each station's
    # position (spatial resolution of the learned loss map). "" uses x, y only. With
    # real terrain around an earth station, 48-6 km brought the per-place error from
    # 2.1 dB (x, y only) to 0.86 dB; use hidden_units: 128 with it.
    position_fourier_periods_km: str = "48,24,12,6"

    # Quality check on the validation snapshots. If the trained model fails it, the
    # simulation keeps the real propagation model for the rest of the run.
    # Maximum Wasserstein-1 distance between the model and the real path loss [dB]
    max_w1_db: float = 0.5
    # Maximum error of the 1, 5, 50, 95 and 99 % percentiles [dB]
    max_percentile_error_db: float = 1.0

    # Use the AI only where it is faster than the real model. Cheap models (FSPL,
    # UMa, UMi) are kept; expensive ones (P.452, terrain) are replaced. After
    # training, the AI time per call (features + draw) is compared with the real
    # model's time measured during the training snapshots.
    only_if_faster: bool = True

    # Every audit_every AI snapshots, also run the real model (its result is not
    # used) to measure the AI error during the run. 0 disables the audit.
    audit_every: int = 0

    # Model and training
    # Number of flows trained with different seeds; each draw comes from one of them
    # at random. Reduces the small bias of the mean level of a single flow (each
    # extra member adds one training time).
    ensemble_size: int = 3
    # Correct the mean level of the AI with half of the validation snapshots (the
    # other half checks the corrected model). Removed a -0.23 dB bias on UMi.
    bias_correction: bool = True
    hidden_units: int = 64
    spline_layers: int = 2
    spline_bins: int = 8
    max_epochs: int = 200
    patience: int = 12
    batch_size: int = 2048
    learning_rate: float = 0.003
    # Seed of the training and of the subsampling (the AI draws during the run are
    # seeded by each snapshot's seed)
    seed: int = 0
    # Save the trained models (.pt) next to the results
    save_models: bool = True

    def validate(self, ctx: str):
        """Check the values of the AI path loss parameters."""
        if not self.enabled:
            return
        if not isinstance(self.train_snapshots, int) or self.train_snapshots < 2:
            raise ValueError(f"{ctx}.train_snapshots must be an integer >= 2")
        if not 0 < self.validation_fraction < 1:
            raise ValueError(f"{ctx}.validation_fraction must be in (0, 1)")
        if self.apply_to not in ("both", "imt", "system"):
            raise ValueError(f"{ctx}.apply_to must be 'both', 'imt' or 'system'")
        for name in ("max_train_samples", "ensemble_size", "hidden_units", "spline_layers", "spline_bins",
                     "max_epochs", "patience", "batch_size"):
            value = getattr(self, name)
            if not isinstance(value, int) or value < 1:
                raise ValueError(f"{ctx}.{name} must be a positive integer")
        try:
            periods = [float(v) for v in str(self.position_fourier_periods_km).replace(";", ",").split(",") if v.strip()]
        except ValueError as exc:
            raise ValueError(f"{ctx}.position_fourier_periods_km must be numbers separated by commas") from exc
        if any(p <= 0 for p in periods):
            raise ValueError(f"{ctx}.position_fourier_periods_km must be positive")
        if not isinstance(self.audit_every, int) or self.audit_every < 0:
            raise ValueError(f"{ctx}.audit_every must be an integer >= 0")
        for name in ("max_w1_db", "max_percentile_error_db", "learning_rate"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{ctx}.{name} must be positive")
