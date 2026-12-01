"""Tests of the AI path loss mode (general.ia_path_loss)."""
import json
import os
import re
import tempfile
import unittest

import numpy as np

from sharc.parameters.parameters_general import ParametersGeneral
from sharc.parameters.parameters_ia_path_loss import ParametersIaPathLoss
from sharc.ia.path_loss_surrogate import compare

try:
    import torch
except ImportError:  # the AI mode is optional
    torch = None

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCENARIO = os.path.join(REPO, "ia_pathloss", "cenarios", "S1_UMa_macro.yaml")


class TestIaPathLossParameters(unittest.TestCase):

    def test_disabled_by_default(self):
        self.assertFalse(ParametersGeneral().ia_path_loss.enabled)

    def test_validation(self):
        p = ParametersIaPathLoss(enabled=True)
        p.validate("general.ia_path_loss")
        for name, value in [("train_snapshots", 1), ("validation_fraction", 1.0),
                            ("apply_to", "everything"), ("audit_every", -1), ("max_w1_db", 0)]:
            bad = ParametersIaPathLoss(enabled=True, **{name: value})
            with self.assertRaises(ValueError, msg=name):
                bad.validate("general.ia_path_loss")

    def test_disabled_skips_validation(self):
        ParametersIaPathLoss(enabled=False, train_snapshots=0).validate("ctx")


class TestCompare(unittest.TestCase):

    def test_identical_samples(self):
        x = np.random.default_rng(0).normal(100, 10, 5000)
        r = compare(x, x)
        self.assertAlmostEqual(r["w1_db"], 0.0)
        self.assertAlmostEqual(r["ks"], 0.0)

    def test_shift(self):
        x = np.random.default_rng(0).normal(100, 10, 5000)
        r = compare(x + 2.0, x)
        self.assertAlmostEqual(r["w1_db"], 2.0, places=6)
        self.assertAlmostEqual(r["p50_error_db"], 2.0, places=6)


@unittest.skipIf(torch is None, "PyTorch is not installed")
class TestFlow(unittest.TestCase):

    def test_spline_inverse_and_logdet(self):
        from sharc.ia.flow import rq_spline
        torch.manual_seed(0)
        x = torch.randn(2000, dtype=torch.float64) * 3
        w, h, d = (torch.randn(2000, 8, dtype=torch.float64), torch.randn(2000, 8, dtype=torch.float64),
                   torch.randn(2000, 7, dtype=torch.float64))
        y, ld = rq_spline(x, w, h, d, 4.0, inverse=False)
        xr, ldi = rq_spline(y, w, h, d, 4.0, inverse=True)
        self.assertLess(float((xr - x).abs().max()), 1e-9)
        self.assertLess(float((ld + ldi).abs().max()), 1e-9)
        eps = 1e-6
        y2, _ = rq_spline(x + eps, w, h, d, 4.0, inverse=False)
        self.assertLess(float((torch.log((y2 - y) / eps) - ld).abs().max()), 1e-3)

    def test_learns_a_bimodal_conditional(self):
        """A LOS/NLOS-like mixture whose weights depend on the input is learned."""
        from sharc.ia.flow import ConditionalFlow, Standardizer, train_flow
        rng = np.random.default_rng(1)
        n = 40000
        d = rng.uniform(1.5, 3.0, n)
        los = rng.random(n) < (3.0 - d) / 1.5
        y = np.where(los, 20 * d + rng.normal(0, 2, n), 35 * d + rng.normal(0, 4, n))
        X = d[:, None]
        std = Standardizer(X, y)
        torch.manual_seed(0)  # the initial weights
        flow = ConditionalFlow(1, hidden=32)
        fit, val = slice(0, 36000), slice(36000, None)
        train_flow(flow, std.cond(X[fit]), std.y(y[fit]), std.cond(X[val]), std.y(y[val]),
                   max_epochs=60, patience=8, batch_size=1024, learning_rate=3e-3, seed=0)
        gen = std.target(flow.sample(std.cond(X[val]), torch.Generator().manual_seed(0)))
        self.assertLess(compare(gen, y[val])["w1_db"], 0.6)


@unittest.skipIf(torch is None, "PyTorch is not installed")
class TestEnsembleAndBias(unittest.TestCase):

    def test_ensemble_mixes_members(self):
        from sharc.ia.flow import ConditionalFlow, EnsembleFlow
        a, b = ConditionalFlow(1), ConditionalFlow(1)
        with torch.no_grad():  # member a draws around -5, member b around +5
            a.net[-1].bias[0], b.net[-1].bias[0] = -5.0, 5.0
            a.net[-1].bias[1] = b.net[-1].bias[1] = -3.0
        ens = EnsembleFlow([a, b])
        s = ens.sample(torch.zeros(20000, 1), torch.Generator().manual_seed(0)).numpy()
        self.assertAlmostEqual(np.mean(s < 0), 0.5, delta=0.02)
        lp = ens.log_prob(torch.tensor([-5.0, 5.0]), torch.zeros(2, 1))
        self.assertAlmostEqual(float(lp[0]), float(lp[1]), places=4)

    def test_bias_correction_removes_a_shift_and_ignores_noise(self):
        from sharc.ia.flow import ConditionalFlow, Standardizer
        from sharc.ia.path_loss_surrogate import BiasCorrection
        rng = np.random.default_rng(0)
        X = rng.uniform(0, 1, (60000, 1))
        y = rng.normal(0, 1, 60000)
        std = Standardizer(X, y)
        flow = ConditionalFlow(1)  # zero last layer: draws N(0, 1) in standardized units
        shifted = BiasCorrection.fit(flow, std, X, y + 0.5)
        self.assertAlmostEqual(float(np.mean(shifted.shift)), 0.5, delta=0.05)
        same = BiasCorrection.fit(flow, std, X[:3000], y[:3000])
        self.assertTrue(np.all(same.shift == 0.0))  # nothing significant to correct


class TestPerLinkTerrain(unittest.TestCase):
    """param_p452.per_link_terrain reads the real profile of every path."""

    def _run(self, tmp, heights):
        import rasterio
        from rasterio.transform import from_bounds
        from sharc.parameters.parameters import Parameters
        from sharc.simulation_downlink import SimulationDownlink
        raster = os.path.join(tmp, f"terrain_{int(heights.max())}.tif")
        with rasterio.open(raster, "w", driver="GTiff", height=heights.shape[0], width=heights.shape[1],
                           count=1, dtype="float32", crs="EPSG:4326",
                           transform=from_bounds(-38.85, -4.15, -38.20, -3.65, heights.shape[1],
                                                 heights.shape[0])) as dst:
            dst.write(heights.astype("float32"), 1)
        p = Parameters()
        p.set_file_name(os.path.join(REPO, "ia_pathloss", "cenarios", "S4_P452_terreno_real.yaml"))
        p.read_params()
        p.single_earth_station.param_p452.profile_raster = raster
        p.general.output_dir = tmp + "/out/"
        sim = SimulationDownlink(p, p.file_name)
        sim.initialize()
        sim.snapshot(write_to_file=False, snapshot_number=1, seed=12345)
        return np.asarray(sim.imt_system_path_loss, dtype=float)

    def test_a_ridge_adds_loss(self):
        with tempfile.TemporaryDirectory() as tmp:
            flat = self._run(tmp, np.zeros((200, 260)))
            ridge = np.zeros((200, 260))
            ridge[:, 120:140] = 600.0  # a north-south wall west of the earth station
            walled = self._run(tmp, ridge)
        self.assertEqual(flat.shape, walled.shape)
        self.assertTrue(np.all(np.isfinite(flat)) and np.all(np.isfinite(walled)))
        self.assertGreater(float(np.mean(walled - flat)), 3.0)


@unittest.skipIf(torch is None, "PyTorch is not installed")
class TestIaPathLossSimulation(unittest.TestCase):

    def test_end_to_end(self):
        """Collect on 8 snapshots, train, switch to the AI and write the report."""
        from sharc.model import Model
        with tempfile.TemporaryDirectory() as tmp:
            with open(SCENARIO) as f:
                text = f.read()
            text = text.replace("num_snapshots: 10000", "num_snapshots: 12")
            text = re.sub(r"output_dir: '[^']*'", f"output_dir: '{tmp}/out/'", text)
            text = re.sub(r"(  output_dir_prefix: \S+\n)", lambda m: m.group(1) + (
                "  ia_path_loss:\n    enabled: true\n    train_snapshots: 8\n    max_epochs: 3\n"
                "    max_w1_db: 100\n    max_percentile_error_db: 100\n    only_if_faster: false\n"
                "    audit_every: 1\n"), text)
            param_file = os.path.join(tmp, "scenario.yaml")
            with open(param_file, "w") as f:
                f.write(text)

            model = Model()
            model.set_param_file(param_file)
            model.initialize()
            while not model.is_finished():
                model.snapshot()
            model.finalize()

            report_file = os.path.join(tmp, "out", "ia_path_loss_report.json")
            self.assertTrue(os.path.exists(report_file))
            with open(report_file) as f:
                report = json.load(f)
            imt = report["models"]["imt"]
            self.assertEqual(imt["mode"], "ai")
            self.assertEqual(imt["real_calls"], 8)  # the training snapshots
            self.assertEqual(imt["ai_calls"], 4)
            self.assertIn("audit", imt)
            self.assertTrue(os.path.exists(os.path.join(tmp, "out", "ia_path_loss_imt.pt")))
            # the results of the AI snapshots are there and finite
            sinr = np.loadtxt(os.path.join(tmp, "out", "imt_dl_sinr.csv"), delimiter=",", skiprows=1)
            self.assertTrue(np.all(np.isfinite(sinr)))

            # second run: load the models saved by the first one instead of training
            text2 = text.replace(f"{tmp}/out/", f"{tmp}/out2/").replace(
                "    train_snapshots: 8\n", f"    train_snapshots: 3\n    pretrained_dir: '{tmp}/out'\n")
            with open(param_file, "w") as f:
                f.write(text2)
            model = Model()
            model.set_param_file(param_file)
            model.initialize()
            while not model.is_finished():
                model.snapshot()
            model.finalize()
            with open(os.path.join(tmp, "out2", "ia_path_loss_report.json")) as f:
                imt2 = json.load(f)["models"]["imt"]
            self.assertEqual(imt2["mode"], "ai")
            self.assertTrue(imt2["pretrained_from"].endswith("ia_path_loss_imt.pt"))
            self.assertEqual(imt2["epochs"], 0)  # nothing trained
            self.assertEqual(imt2["ai_calls"], 9)


if __name__ == "__main__":
    unittest.main()
