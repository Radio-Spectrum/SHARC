import csv
import gzip
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

import numpy as np

from sharc.parameters.parameters_general import ParametersGeneral
from sharc.support.enumerations import StationType
from sharc.support.interference_environment import (
    DISTANCE_FIELDS, InterferenceEnvironmentCollector,
)
from sharc.plot_interference_distance import create_plot, load_samples


def station(kind, x, y, z, buildings, floors):
    n = len(x)
    return SimpleNamespace(station_type=kind, num_stations=n,
                           x=np.array(x, dtype=float), y=np.array(y, dtype=float),
                           z=np.array(z, dtype=float), indoor=np.ones(n, dtype=bool),
                           building_id=np.array(buildings), floor=np.array(floors))


def read_pairs(directory):
    with gzip.open(Path(directory)/"interference_by_distance.csv.gz", "rt", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


class InterferenceDistanceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.rx = station(StationType.WIFI_APS, [0], [0], [1], [1], [0])
        self.tx = station(StationType.WIFI_STA, [3, 0, 6], [4, 0, 8], [4, 1, 1],
                          [1, 1, 2], [1, 0, 0])

    def collect(self, collector, number, powers):
        collector.begin_snapshot(number)
        collector.add(self.rx, [0], self.tx, [0, 1, 2], [powers], "INTRA")
        collector.expect(self.rx, [0], [sum(powers)], "INTRA")
        collector.finish_snapshot()

    def test_real_3d_distance_positive_pairs_and_metadata(self):
        c = InterferenceEnvironmentCollector("DOWNLINK", self.directory)
        self.collect(c, 1, [2., 0., 4.])
        rows = read_pairs(self.directory)
        self.assertEqual(len(rows), 2)
        first, second = rows
        self.assertAlmostEqual(float(first["distance_2d_m"]), 5.)
        self.assertAlmostEqual(float(first["distance_3d_m"]), np.sqrt(34))
        self.assertEqual(first["environment"], "same_building_different_floor")
        self.assertEqual(second["environment"], "different_buildings")
        self.assertEqual(first["receiver_id"], "0")
        self.assertEqual(first["transmitter_floor"], "1")
        self.assertAlmostEqual(float(first["interference_dbm"]), 10*np.log10(2.))
        self.assertEqual(sum(float(r["interference_mw"]) for r in rows), 6.)

    def test_duplicate_transmitter_ids_are_one_physical_pair(self):
        c = InterferenceEnvironmentCollector("UPLINK", self.directory)
        c.begin_snapshot(1)
        c.add(self.rx, [0], self.tx, [0, 0], [[1., 2.]], "INTRA")
        c.expect(self.rx, [0], [3.], "INTRA")
        c.finish_snapshot()
        rows = read_pairs(self.directory)
        self.assertEqual(len(rows), 1)
        self.assertEqual(float(rows[0]["interference_mw"]), 3.)

    def test_snapshot_streaming_single_header_and_updated_geometry(self):
        c = InterferenceEnvironmentCollector("DOWNLINK", self.directory)
        self.collect(c, 1, [1., 0., 0.])
        self.tx.x[0] = 0.
        self.tx.y[0] = 0.
        self.tx.z[0] = 7.
        self.collect(c, 2, [2., 0., 0.])
        c.flush(self.directory)
        c.flush(self.directory)
        rows = read_pairs(self.directory)
        self.assertEqual([r["snapshot"] for r in rows], ["1", "2"])
        self.assertEqual(float(rows[1]["distance_3d_m"]), 6.)
        with gzip.open(self.directory/"interference_by_distance.csv.gz", "rt") as stream:
            self.assertEqual(stream.read().count(",".join(DISTANCE_FIELDS)), 1)

    def test_optional_collection_does_not_change_existing_statistics(self):
        off = InterferenceEnvironmentCollector("DOWNLINK")
        on = InterferenceEnvironmentCollector("DOWNLINK", self.directory)
        for c in (off, on):
            self.collect(c, 1, [1., 0., 2.])
        self.assertEqual(off.summary_rows(), on.summary_rows())
        self.assertIsNone(off._distance_directory)

    def test_external_and_imt_pairs_are_not_mixed_into_wifi_scatter(self):
        c = InterferenceEnvironmentCollector("UPLINK", self.directory)
        imt = station(StationType.IMT_BS, [0], [0], [20], [-1], [-1])
        c.begin_snapshot(1)
        c.add(self.rx, [0], imt, [0], [[2.]], "EXTERNAL")
        c.expect(self.rx, [0], [2.], "EXTERNAL")
        c.add(imt, [0], self.tx, [0], [[1.]], "EXTERNAL")
        c.expect(imt, [0], [1.], "EXTERNAL")
        c.finish_snapshot()
        self.assertEqual(read_pairs(self.directory), [])

    def test_sensing_pause_and_failed_decomposition_do_not_export_pairs(self):
        c = InterferenceEnvironmentCollector("DOWNLINK", self.directory)
        c.begin_snapshot(1)
        with c.suspended():
            c.add(self.rx, [0], self.tx, [0], [[99.]], "INTRA")
        c.add(self.rx, [0], self.tx, [0], [[2.]], "INTRA")
        c.expect(self.rx, [0], [3.], "INTRA")
        with self.assertRaises(ValueError):
            c.finish_snapshot()
        self.assertFalse((self.directory/"interference_by_distance.csv.gz").exists())

    def test_parameters_default_and_quoted_false(self):
        self.assertFalse(ParametersGeneral().collect_interference_by_distance)
        config = self.directory/"config.yaml"
        config.write_text('general:\n  system: WIFI\n  collect_interference_by_distance: "false"\n', encoding="utf-8")
        p = ParametersGeneral()
        p.load_parameters_from_file(str(config))
        self.assertIs(p.collect_interference_by_distance, False)
        config.write_text('general:\n  system: WIFI\n  collect_interference_by_distance: unexpected\n', encoding="utf-8")
        with self.assertRaises(ValueError):
            p.load_parameters_from_file(str(config))

    def test_plot_sampling_is_bounded_reproducible_and_keeps_exact_counts(self):
        c = InterferenceEnvironmentCollector("DOWNLINK", self.directory)
        for n in range(1, 12):
            self.collect(c, n, [float(n), 0., 2.])
        path = self.directory/"interference_by_distance.csv.gz"
        samples, stats = load_samples(path, max_points=3)
        again, _ = load_samples(path, max_points=3)
        for env in samples:
            self.assertEqual(len(samples[env]), 3)
            np.testing.assert_array_equal(samples[env], again[env])
            self.assertEqual(stats[env]["pair_samples"], 11)
        self.assertEqual(stats["same_building_different_floor"]["sum_interference_mw"], 66.)
        png = create_plot([path], self.directory/"plot", labels=["Test"], max_points=3)
        self.assertGreater(png.stat().st_size, 1000)
        self.assertTrue(png.with_suffix(".pdf").is_file())

    def test_zero_distance_is_retained_in_csv_and_reported_not_logged(self):
        c = InterferenceEnvironmentCollector("DOWNLINK", self.directory)
        self.collect(c, 1, [0., 2., 0.])
        rows = read_pairs(self.directory)
        self.assertEqual(float(rows[0]["distance_3d_m"]), 0.)
        samples, stats = load_samples(self.directory/"interference_by_distance.csv.gz")
        env = "same_building_same_floor"
        self.assertEqual(stats[env]["zero_distance_samples"], 1)
        self.assertEqual(len(samples[env]), 0)


if __name__ == "__main__":
    unittest.main()
