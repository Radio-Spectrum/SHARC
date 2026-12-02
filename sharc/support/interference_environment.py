"""Receiver-side interference contributions grouped by endpoint environment.

This is an observer of already computed link powers. It draws no random values
and never changes a channel, a transmitter state, or an existing result series.
"""

from collections import defaultdict
from contextlib import contextmanager
import csv
import gzip
from pathlib import Path

import numpy as np


ENVIRONMENTS = (
    "same_building_same_floor",
    "same_building_different_floor",
    "different_buildings",
    "indoor_to_outdoor",
    "outdoor_to_indoor",
    "outdoor_to_outdoor",
    "unclassified",
)
TOTAL = "all_environments"
FIELDS = (
    "snapshot", "first_snapshot", "last_snapshot", "snapshots", "imt_link",
    "receiver_type", "interference_type", "environment", "receiver_samples",
    "receiver_samples_with_interference", "sum_interference_mw",
    "mean_interference_mw", "mean_interference_dbm",
    "mean_interference_mw_when_present", "mean_interference_dbm_when_present",
    "share_of_interference_pct",
)
DISTANCE_FIELDS = (
    "snapshot", "imt_link", "receiver_type", "receiver_id", "transmitter_type",
    "transmitter_id", "interference_type", "environment", "distance_2d_m",
    "distance_3d_m", "interference_mw", "interference_dbm", "receiver_indoor",
    "receiver_building_id", "receiver_floor", "transmitter_indoor",
    "transmitter_building_id", "transmitter_floor",
)
WIFI_TYPES = {"WIFI_APS", "WIFI_STA"}


def _kind(station):
    kind = station.station_type
    return getattr(kind, "name", str(kind))


def _metadata(station, indices, cache=None):
    indices = np.asarray(indices, dtype=int)
    metadata = None if cache is None else cache.get(id(station))
    if metadata is None:
        n = station.num_stations
        indoor = getattr(station, "indoor", None)
        known = np.full(n, indoor is not None, dtype=bool)
        indoor = np.zeros(n, dtype=bool) if indoor is None else np.asarray(indoor, dtype=bool)
        buildings = getattr(station, "building_id", None)
        floors = getattr(station, "floor", None)
        buildings = np.full(n, -1) if buildings is None else np.asarray(buildings, dtype=int)
        floors = np.full(n, -1) if floors is None else np.asarray(floors, dtype=int)
        metadata = indoor, buildings, floors, known
        if cache is not None:
            cache[id(station)] = metadata
    return tuple(values[indices] for values in metadata)


def classify_pairs(receiver, receiver_ids, transmitter, transmitter_ids, _cache=None):
    """Return disjoint categories, with rows=receivers and columns=transmitters.

    Negative/absent building IDs never establish that two indoor nodes belong
    to the same building or to different buildings. Floor numbers are compared
    only after establishing that both nodes belong to the same building.
    """
    ri, rb, rf, rk = _metadata(receiver, receiver_ids, _cache)
    ti, tb, tf, tk = _metadata(transmitter, transmitter_ids, _cache)
    shape = len(receiver_ids), len(transmitter_ids)
    if rk.all() and tk.all():
        # Common IMT links: an outdoor BS, or indoor UEs whose building ID
        # is unknown. Classification then depends on just one endpoint.
        if not ti.any():
            return np.broadcast_to(np.where(ri, 4, 5)[:, None], shape)
        if not ri.any():
            return np.broadcast_to(np.where(ti, 3, 5)[None, :], shape)
        if ti.all() and np.all(~ri | (rb < 0)):
            return np.broadcast_to(np.where(ri, 6, 3)[:, None], shape)
        if ri.all() and np.all(~ti | (tb < 0)):
            return np.broadcast_to(np.where(ti, 6, 4)[None, :], shape)
    ri, rb, rf, rk = (a[:, None] for a in (ri, rb, rf, rk))
    ti, tb, tf, tk = (a[None, :] for a in (ti, tb, tf, tk))
    result = np.full(shape, 6, dtype=np.uint8)
    known = rk & tk
    both_inside = known & ri & ti
    known_buildings = (rb >= 0) & (tb >= 0)
    same_building = both_inside & known_buildings & (rb == tb)
    known_floors = (rf >= 0) & (tf >= 0)
    result[same_building & known_floors & (rf == tf)] = 0
    result[same_building & known_floors & (rf != tf)] = 1
    result[both_inside & known_buildings & (rb != tb)] = 2
    result[known & ~ri & ti] = 3
    result[known & ri & ~ti] = 4
    result[known & ~ri & ~ti] = 5
    return result


def _dbm(power):
    if power is None:
        return None
    return float(10 * np.log10(power)) if power > 0 else -np.inf


class InterferenceEnvironmentCollector:
    """Collect powers per receiver/resource, export compact snapshot statistics.

    IMT uplink receivers have one sample for each scheduled resource group,
    matching the simulator's existing BS interference arrays. No desired signal
    or receiver noise is included. Means are calculated in mW before conversion.
    """

    def __init__(self, imt_link, distance_output_directory=None):
        self.imt_link = imt_link
        self.snapshot = None
        self._paused = 0
        self._receivers = {}
        self._metadata_cache = {}
        self._links = {}
        self._pending = []
        self._cumulative = {}
        self._first_write = True
        self._distance_directory = (None if distance_output_directory is None
                                    else Path(distance_output_directory))
        self._distance_first_write = True

    @property
    def recording(self):
        return self.snapshot is not None and not self._paused

    @contextmanager
    def suspended(self):
        self._paused += 1
        try:
            yield
        finally:
            self._paused -= 1

    def begin_snapshot(self, snapshot):
        if self.snapshot is not None:
            raise RuntimeError("Previous interference environment snapshot was not finished")
        self.snapshot = int(snapshot)
        self._receivers = {}
        self._metadata_cache = {}
        self._links = {}

    @staticmethod
    def _keys(station, indices, resources, component):
        indices = np.asarray(indices, dtype=int)
        resources = np.zeros(len(indices), dtype=int) if resources is None else np.asarray(resources, dtype=int)
        if resources.shape != indices.shape:
            raise ValueError("Receiver resources and IDs must have the same shape")
        kind = _kind(station)
        return [(kind, component, int(i), int(r)) for i, r in zip(indices, resources)]

    def add(self, receiver, receiver_ids, transmitter, transmitter_ids, powers_mw,
            component, receiver_resources=None):
        if not self.recording:
            return
        powers = np.asarray(powers_mw, dtype=float)
        shape = (len(receiver_ids), len(transmitter_ids))
        if powers.shape != shape:
            raise ValueError(f"Interference matrix has shape {powers.shape}, expected {shape}")
        if not np.isfinite(powers).all() or np.any(powers < 0):
            raise ValueError("Environment contributions must be finite nonnegative mW")
        if not powers.size or not np.any(powers):
            return
        receiver_ids = np.asarray(receiver_ids, dtype=int)
        transmitter_ids = np.asarray(transmitter_ids, dtype=int)
        resources = np.zeros(len(receiver_ids), dtype=int) if receiver_resources is None else np.asarray(receiver_resources, dtype=int)
        if resources.shape != receiver_ids.shape or np.any(resources < 0):
            raise ValueError("Invalid receiver resources")
        key = id(receiver), id(transmitter), component
        link = self._links.get(key)
        needed_resources = int(resources.max()) + 1
        if link is None:
            link = {"receiver": receiver, "transmitter": transmitter,
                    "powers": np.zeros((receiver.num_stations, needed_resources,
                                        transmitter.num_stations))}
            self._links[key] = link
        elif link["powers"].shape[1] < needed_resources:
            old = link["powers"]
            grown = np.zeros((old.shape[0], max(needed_resources, 2 * old.shape[1]), old.shape[2]))
            grown[:, :old.shape[1], :] = old
            link["powers"] = grown
        # Buffer numeric powers first, then classify each station pair once at
        # the end of the snapshot. add.at also sums repeated BS IDs (beams).
        np.add.at(link["powers"], (receiver_ids[:, None], resources[:, None],
                                  transmitter_ids[None, :]), powers)

    def _classify_link(self, link, component):
        receiver, transmitter = link["receiver"], link["transmitter"]
        matrix = link["powers"]
        resources_per_receiver = matrix.shape[1]
        matrix = matrix.reshape((-1, transmitter.num_stations))
        active_rows = np.flatnonzero(np.any(matrix > 0, axis=1))
        active_columns = np.flatnonzero(np.any(matrix > 0, axis=0))
        receiver_ids = active_rows // resources_per_receiver
        resources = active_rows % resources_per_receiver
        powers = matrix[np.ix_(active_rows, active_columns)]
        categories = classify_pairs(receiver, receiver_ids, transmitter, active_columns,
                                    self._metadata_cache)
        rows = np.arange(len(receiver_ids))
        if categories.strides[1] == 0:
            grouped = np.zeros((len(receiver_ids), len(ENVIRONMENTS)))
            grouped[rows, categories[:, 0]] = powers.sum(axis=1)
        else:
            bins = rows[:, None] * len(ENVIRONMENTS) + categories
            grouped = np.bincount(bins.ravel(), weights=powers.ravel(),
                                  minlength=len(receiver_ids) * len(ENVIRONMENTS)).reshape(
                                      len(receiver_ids), len(ENVIRONMENTS))
        for key, values in zip(self._keys(receiver, receiver_ids, resources, component), grouped):
            record = self._receivers.get(key)
            if record is None:
                record = {"powers": np.zeros(len(ENVIRONMENTS)), "expected": None}
                self._receivers[key] = record
            record["powers"] += values
        if (self._distance_directory is not None and component == "INTRA" and
                _kind(receiver) in WIFI_TYPES and _kind(transmitter) in WIFI_TYPES):
            return receiver, receiver_ids, transmitter, active_columns, powers, categories

    def _distance_rows(self, batch):
        """One positive, undesired Wi-Fi Tx/Rx contribution per snapshot.

        Wi-Fi intra-system propagation uses the physical endpoint coordinates,
        without IMT wrap-around. Keep this export scoped to those same links.
        """
        receiver, receiver_ids, transmitter, transmitter_ids, powers, categories = batch
        rows, columns = np.nonzero(powers)
        rx, tx = receiver_ids[rows], transmitter_ids[columns]
        dx = np.asarray(receiver.x)[rx] - np.asarray(transmitter.x)[tx]
        dy = np.asarray(receiver.y)[rx] - np.asarray(transmitter.y)[tx]
        dz = np.asarray(receiver.z)[rx] - np.asarray(transmitter.z)[tx]
        d2 = np.hypot(dx, dy)
        d3 = np.hypot(d2, dz)
        if not np.isfinite(d3).all():
            raise ValueError("Wi-Fi pair distances must be finite")
        values = powers[rows, columns]
        dbm = 10 * np.log10(values)
        ri, rb, rf, rk = _metadata(receiver, rx, self._metadata_cache)
        ti, tb, tf, tk = _metadata(transmitter, tx, self._metadata_cache)
        environment = np.asarray(ENVIRONMENTS)[categories[rows, columns]]
        receiver_kind, transmitter_kind = _kind(receiver), _kind(transmitter)
        for i in range(len(values)):
            yield (
                self.snapshot, self.imt_link, receiver_kind, int(rx[i]),
                transmitter_kind, int(tx[i]), "INTRA", environment[i],
                float(d2[i]), float(d3[i]), float(values[i]), float(dbm[i]),
                bool(ri[i]) if rk[i] else None, int(rb[i]), int(rf[i]),
                bool(ti[i]) if tk[i] else None, int(tb[i]), int(tf[i]),
            )

    def _write_distance_snapshot(self, batches):
        # Stream one snapshot at a time. Raw pairs do not accumulate between
        # result flushes; level 1 compression limits disk size and CPU cost.
        path = self._distance_directory / "interference_by_distance.csv.gz"
        mode = "wt" if self._distance_first_write else "at"
        with gzip.open(path, mode, compresslevel=1, newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            if self._distance_first_write:
                writer.writerow(DISTANCE_FIELDS)
            for batch in batches:
                writer.writerows(self._distance_rows(batch))
        self._distance_first_write = False

    def expect(self, receiver, receiver_ids, powers_mw, component, receiver_resources=None):
        if not self.recording:
            return
        powers = np.asarray(powers_mw, dtype=float).reshape(-1)
        if len(powers) != len(receiver_ids) or not np.isfinite(powers).all() or np.any(powers < 0):
            raise ValueError("Expected receiver powers must be finite nonnegative mW")
        for key, power in zip(self._keys(receiver, receiver_ids, receiver_resources, component), powers):
            record = self._receivers.get(key)
            if record is None:
                record = {"powers": np.zeros(len(ENVIRONMENTS)), "expected": None}
                self._receivers[key] = record
            record["expected"] = float(power)

    def _row(self, receiver_type, component, environment, n, present, power,
             total_power, first_snapshot, last_snapshot, snapshots):
        mean = power / n if n else None
        conditional = power / present if present else None
        return dict(zip(FIELDS, (
            last_snapshot, first_snapshot, last_snapshot, snapshots, self.imt_link,
            receiver_type, component, environment, n, present, power,
            mean, _dbm(mean), conditional, _dbm(conditional),
            100 * power / total_power if total_power > 0 else None,
        )))

    def finish_snapshot(self):
        if self.snapshot is None:
            return
        distance_batches = []
        for (_, _, component), link in self._links.items():
            batch = self._classify_link(link, component)
            if batch is not None:
                distance_batches.append(batch)
        groups = defaultdict(list)
        for key, record in self._receivers.items():
            expected = record["expected"]
            observed = float(record["powers"].sum())
            if expected is None or not np.isclose(observed, expected, rtol=1e-9, atol=1e-30):
                raise ValueError(f"Environment powers do not match existing receiver interference: {key}, {observed} vs {expected} mW")
            groups[key[:2]].append(record["powers"])
        if self._distance_directory is not None:
            self._write_distance_snapshot(distance_batches)
        for (kind, component), values in sorted(groups.items()):
            matrix = np.asarray(values)
            all_powers = matrix.sum(axis=1)
            total = float(all_powers.sum())
            for i, environment in enumerate((*ENVIRONMENTS, TOTAL)):
                samples = matrix[:, i] if i < len(ENVIRONMENTS) else all_powers
                n, present, power = len(samples), int(np.count_nonzero(samples)), float(samples.sum())
                self._pending.append(self._row(kind, component, environment, n, present, power,
                                               total, self.snapshot, self.snapshot, 1))
                acc = self._cumulative.setdefault((kind, component, environment), {
                    "n": 0, "present": 0, "power": 0.0, "first": self.snapshot,
                    "last": self.snapshot, "snapshots": 0,
                })
                acc["n"] += n
                acc["present"] += present
                acc["power"] += power
                acc["last"] = self.snapshot
                acc["snapshots"] += 1
        self._receivers = {}
        self._links = {}
        self._metadata_cache = {}
        self.snapshot = None

    def summary_rows(self):
        rows = []
        for (kind, component, environment), acc in sorted(self._cumulative.items()):
            total = self._cumulative[(kind, component, TOTAL)]["power"]
            rows.append(self._row(kind, component, environment, acc["n"], acc["present"],
                                  acc["power"], total, acc["first"], acc["last"], acc["snapshots"]))
        return rows

    def flush(self, output_directory):
        directory = Path(output_directory)
        path = directory / "interference_by_environment.csv"
        with path.open("w" if self._first_write else "a", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            if self._first_write:
                writer.writeheader()
            writer.writerows(self._pending)
        self._pending.clear()
        self._first_write = False
        with (directory / "interference_by_environment_summary.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(self.summary_rows())


def record_environment(simulation, powers_mw, *, receiver, receiver_ids,
                       transmitter, transmitter_ids, component="EXTERNAL",
                       receiver_resources=None, axis=1):
    collector = getattr(simulation, "environment_collector", None)
    if collector is None or not collector.recording:
        return
    receiver_ids = np.asarray(receiver_ids, dtype=int).reshape(-1)
    transmitter_ids = np.asarray(transmitter_ids, dtype=int).reshape(-1)
    powers = np.asarray(powers_mw, dtype=float)
    if axis == 0:
        powers = powers.T
    elif axis is None:
        powers = powers.reshape((len(receiver_ids), len(transmitter_ids)))
    resources = None if receiver_resources is None else np.asarray(receiver_resources, dtype=int).reshape(-1)
    # Legacy CSV samples are TX nodes, whereas this analysis is explicitly at
    # the receivers used for link SINR. Do not include extra CCA/sample nodes.
    system = getattr(simulation, "system", None)
    roles = {"WIFI_APS": "ap_rx", "WIFI_STA": "sta_rx"}
    role = roles.get(_kind(receiver))
    if role and system is not None and hasattr(system, role):
        selected = np.isin(receiver_ids, getattr(system, role))
        powers = powers[selected, :]
        receiver_ids = receiver_ids[selected]
        if resources is not None:
            resources = resources[selected]
    collector.add(receiver, receiver_ids, transmitter, transmitter_ids, powers,
                  component, resources)


def sum_environment(simulation, powers_mw, *, receiver, receiver_ids,
                    transmitter, transmitter_ids, component="EXTERNAL",
                    receiver_resources=None, axis=None):
    # Keep the original reduction, including its order and dtype. Classification
    # only observes its input; no propagation model is called a second time.
    total = np.sum(powers_mw, axis=axis)
    record_environment(simulation, powers_mw, receiver=receiver, receiver_ids=receiver_ids,
                       transmitter=transmitter, transmitter_ids=transmitter_ids,
                       component=component, receiver_resources=receiver_resources, axis=axis)
    return total
