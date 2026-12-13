"""Getting Started guides: step-by-step set-up of a study for every service SHARC can model, and short lessons on
each area of the application. Pure data (no Qt): `ui/shell/guide_page.py` plays them next to the real parameter
pages, highlights the parameters of each step and ticks a step once they are edited.

The engine accepts five system types (SINGLE_EARTH_STATION, SINGLE_SPACE_STATION, HAPS, MSS_SS, MSS_D2D).
Services such as FSS, FS, EESS, METSAT, RAS or RNSS are studied as a single earth or space station configured for
that service: these guides say which engine options model it (antenna pattern, pointing, channel model) and why.
`apply` only sets engine *options* (a pattern, a pointing mode, a channel model, a role flag). Numbers that belong
to the study (frequency, antenna size, noise temperature, protection criterion) are never invented here: the step
says where they come from and the user types them.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Optional, Tuple

# --------------------------------------------------------------------------- tree pages
SIM = "param:Simulation"
TOPO = "param:IMT network/Topology"
SPECTRUM = "param:IMT network/Spectrum"
BS_ANT = "param:IMT network/Base station/Antenna"
ES = "param:Other system/Earth station"
ES_ANT = "param:Other system/Earth station/Antenna"
ES_PROP = "param:Propagation/Earth station links"
SS = "param:Other system/Space station"
SS_ANT = "param:Other system/Space station/Antenna"
SS_PROP = "param:Propagation/Space station links"
HAPS = "param:Other system/HAPS"
HAPS_PROP = "param:Propagation/HAPS links"
MSS = "param:Other system/MSS space station"
MSS_ANT = "param:Other system/MSS space station/Antenna"
MSS_PROP = "param:Propagation/MSS space station links"
D2D = "param:Other system/MSS direct-to-device"
D2D_ANT = "param:Other system/MSS direct-to-device/Antenna"
D2D_PROP = "param:Propagation/MSS direct-to-device links"
IMT_PROP = "param:Propagation/IMT links"

GROUPS = (
    ("ground", "Protect a station on the ground", "IMT interferes with a receiver on the Earth's surface."),
    ("space", "Protect a satellite receiver", "IMT interferes with a receiver in orbit."),
    ("into_imt", "Interference into IMT", "Another system transmits and IMT is the victim."),
    ("imt_space", "IMT from the sky", "The IMT base stations are on satellites or high platforms."),
    ("basics", "First steps", "Start here if SHARC is new to you."),
    ("concepts", "Interference concepts", "The ideas behind every study, shown on the real parameters."),
    ("tools", "Tools and data", "The parts of the application around the parameters."),
)


@dataclass(frozen=True)
class GuideStep:
    key: str
    title: str
    concept: str                                   # what it is and why it matters for interference
    action: str = ""                               # what to do now, in the open page
    page: Optional[str] = None                     # "param:<node>" or a workbench page key
    keys: Tuple[str, ...] = ()                     # parameters of this step: highlighted, ticked when edited
    apply: Tuple[Tuple[str, Any], ...] = ()        # engine options this guide recommends (never study numbers)
    target: Optional[str] = None                   # widget to point at with "Show me"
    tip: str = ""


@dataclass(frozen=True)
class Guide:
    key: str
    title: str
    group: str
    summary: str
    glyph: str
    overview: str                                  # the service and what is protected, in plain words
    path: Tuple[str, str, str]                     # interferer, channel, victim (drawn as a diagram)
    steps: Tuple[GuideStep, ...] = field(default_factory=tuple)


# =========================================================================== shared steps
def _system(system: str, role: str, link: str) -> GuideStep:
    return GuideStep(
        "system", "Choose the system type",
        f"SHARC models the other service with one of five system types. {role} The IMT link direction decides "
        "which IMT stations transmit: on the downlink the base stations, on the uplink the user equipment.",
        action=f"Apply the suggested settings, then choose the IMT link direction. {link}",
        page=SIM, keys=("general.system", "general.imt_link"), apply=(("general.system", system),),
        tip="Run the downlink and the uplink as two studies: the interferers, their power and their antennas "
            "are different.")


_OVERLAP = GuideStep(
    "overlap", "Co-channel or adjacent channel",
    "Co-channel: the IMT carrier and the victim band overlap, and the in-band IMT power reaches the receiver "
    "(scaled by the overlap). Adjacent channel: the bands do not overlap; only the IMT unwanted emissions (ACLR or "
    "spectral mask) and the victim's limited selectivity (ACS) let power through. SHARC computes both, each "
    "switched on separately.",
    action="Switch on the case(s) you study. For adjacent channel, choose the IMT emission model in IMT network > "
           "Spectrum and type the victim's adjacent-channel selectivity.",
    page=SIM, keys=("general.enable_cochannel", "general.enable_adjacent_channel"),
    tip="With no overlap and no adjacent-channel model, no IMT power reaches the victim; the analysis map says so.")


def _band(prefix: str, page: str, what: str) -> GuideStep:
    return GuideStep(
        "band", "Victim frequency and bandwidth",
        f"The band {what} receives in. SHARC compares it with the IMT carrier (IMT network > Spectrum) to find the "
        "overlap: only the overlapping part of the IMT power counts as co-channel interference.",
        action="Type the centre frequency and the bandwidth of the victim receiver, in MHz.",
        page=page, keys=(f"{prefix}.frequency", f"{prefix}.bandwidth"),
        tip="Values come from the system's filing or from the characteristics table of your study.")


def _receiver(prefix: str, page: str, acs: Tuple[str, ...] = ()) -> GuideStep:
    extra = (" For adjacent-channel studies, also set how the receiver rejects the IMT channel next to its band "
             "(adjacent-channel reception 'ACS' and its selectivity in dB).") if acs else ""
    return GuideStep(
        "receiver", "Receiver noise and polarization",
        "Protection criteria are usually written as I/N: the interference over the receiver's thermal noise "
        "N = kTB (Boltzmann's constant x noise temperature x bandwidth). The noise temperature T sets N: a "
        "colder, more sensitive receiver has a lower N and tolerates less interference. Polarization loss "
        "accounts for the mismatch between the IMT polarization and the victim's; the engine needs it and refuses "
        "to run without it." + extra,
        action="Type the noise temperature (K) and the polarization loss (dB) of your study.",
        page=page, keys=(f"{prefix}.noise_temperature", f"{prefix}.polarization_loss") + acs,
        tip="ITU-R P.619 suggests a constant 3 dB polarization loss for Monte Carlo studies.")


def _imt_network() -> GuideStep:
    return GuideStep(
        "network", "Describe the IMT network",
        "The interferers. Topology places the base stations: a macro-cell grid, hotspots, a single site, a whole "
        "country, or real sites from a database (Data > Station database). Every snapshot drops user equipment, "
        "schedules it and applies power control, so the emitted power comes from the engine, not from a fixed "
        "number.",
        action="Choose the topology, then check the carrier (Spectrum), the base station and its antenna.",
        page=TOPO, keys=("imt.topology.type", "imt.frequency", "imt.bandwidth"),
        tip="The IMT defaults are a standard macro-cell layout: you can run first and refine later.")


def _intro(overview: str, path: Tuple[str, str, str]) -> GuideStep:
    return GuideStep(
        "intro", "What you are studying",
        f"{overview} In this study the {path[0]} transmit, the signal travels over a {path[1].lower()}, and the "
        f"{path[2]} receives it as interference. The guide follows that chain: who interferes, how the power "
        "travels, who suffers and how much is tolerable.",
        action="Read the card, then press Next. Every step opens the right page and cuts out the parameters it is "
               "about; you can type in them directly while the guide is open.",
        tip="Back and Next move between steps; Close guide leaves what you already set in place.")


def _imt_carrier() -> GuideStep:
    return GuideStep(
        "imt_carrier", "The IMT carrier",
        "The IMT channel: its centre frequency and bandwidth. The bandwidth is split into resource blocks shared "
        "by the scheduled users. SHARC compares this channel with the victim band: the part that overlaps is "
        "co-channel interference, the rest can only arrive through adjacent-channel effects.",
        action="Check the IMT centre frequency and channel bandwidth (MHz) of your study.",
        page=SPECTRUM, keys=("imt.frequency", "imt.bandwidth"),
        tip="The 3D scene's spectrum plot shows both bands and their overlap.")


def _emissions(rx_keys: Tuple[str, ...]) -> GuideStep:
    return GuideStep(
        "emissions", "Adjacent channel: emissions and selectivity",
        "Outside its own channel an IMT transmitter still leaks power. SHARC models the leak either with the ACLR "
        "(adjacent-channel leakage ratio: dB below the in-band power, spread over the non-overlapping part of the "
        "victim band) or with a spectral emission mask integrated over the victim band. On the receiving side, the "
        "victim's filter does not reject the IMT channel completely: its adjacent-channel selectivity (ACS) "
        "attenuates the IMT power that falls outside the victim band. The engine adds both contributions as "
        "powers.",
        action="Only for adjacent-channel studies: choose the IMT emission model and its value here; the victim's "
               "ACS is on the victim page (next steps).",
        page=SPECTRUM, keys=("imt.adjacent_ch_emissions", "imt.spectral_mask", "imt.bs.adjacent_ch_leak_ratio")
        + rx_keys,
        tip="Emission model 'OFF' and victim reception 'OFF' together leave no adjacent-channel path: the engine "
            "refuses that combination.")


def _bs_antenna() -> GuideStep:
    return GuideStep(
        "bs_antenna", "IMT base-station antenna",
        "An IMT base station uses an antenna array: rows and columns of elements whose signals are phased to form "
        "a beam towards each scheduled user. In every snapshot the beams point somewhere else, so the victim sees "
        "sometimes a main beam, usually the side lobes. The element pattern (ITU-R M.2101 by default), the array "
        "size and the mechanical downtilt decide how much power goes towards the horizon.",
        action="Check the array size, the element pattern and the downtilt. The polar diagram follows every change.",
        page=BS_ANT, keys=("imt.bs.antenna.pattern", "imt.bs.antenna.array.element_pattern",
                           "imt.bs.antenna.array.n_rows", "imt.bs.antenna.array.n_columns",
                           "imt.bs.antenna.array.downtilt"),
        tip="'Gain & directivity maps...' shows the composite beam of the array.")


def _bs_power() -> GuideStep:
    return GuideStep(
        "bs_power", "Base-station power and load",
        "Conducted power is the power the base station feeds to its antenna. On the downlink the engine adds the "
        "array gain and splits the power equally among the users scheduled in each sector, one beam each. The "
        "load probability is the chance that a base station transmits in a snapshot: at 20 % only one in five "
        "stations is active at a time, which is how network load enters the statistics.",
        action="Type the conducted power (dBm) and the load probability of your study, and check the antenna "
               "height.",
        page="param:IMT network/Base station",
        keys=("imt.bs.conducted_power", "imt.bs.load_probability", "imt.bs.height"),
        tip="Load probability is one of the strongest levers on aggregate interference: use the value your study "
            "prescribes.")


def _ue_power() -> GuideStep:
    return GuideStep(
        "ue", "User equipment and uplink power control",
        "In each snapshot the engine drops users in every cell and schedules a number of them per base station. "
        "On the uplink each user sets its power by open-loop power control: P = min(Pcmax, P0 + 10 log10(M) + "
        "alpha x path loss), where M is the number of resource blocks. Users far from their base station transmit "
        "more, and they are often the ones closer to the victim. Indoor users add building-entry loss.",
        action="Check the number of scheduled users per base station and the power-control settings (P0, alpha, "
               "Pcmax). They matter most for uplink studies.",
        page="param:IMT network/User equipment",
        keys=("imt.ue.k", "imt.ue.indoor_percent", "imt.ue.tx_power_control", "imt.ue.p_o_pusch", "imt.ue.alpha",
              "imt.ue.p_cmax"),
        tip="On the downlink the users only decide where the beams point; their power does not matter.")


def _snapshots() -> GuideStep:
    return GuideStep(
        "snapshots", "Snapshots and random seed",
        "Each snapshot is one random picture of the network. The interference distribution converges as snapshots "
        "add up; the tail of the distribution (rare, strong interference, the part short-term criteria look at) "
        "needs many more snapshots than the median. The seed makes a run repeatable: the same seed gives the same "
        "snapshots, and the 3D scene uses it for its first snapshot.",
        action="Set the number of snapshots and keep a fixed seed while you compare variants of the scenario.",
        page=SIM, keys=("general.num_snapshots", "general.seed"),
        tip="Run a few hundred snapshots first; if a small change of the scenario moves the result a lot, add "
            "more.")


def _results() -> GuideStep:
    return GuideStep(
        "results", "Read the results",
        "The main result is the CDF of the interference (I/N, or I in dBm) over all snapshots: for every level, "
        "the fraction of snapshots below it. A criterion such as 'I/N must not exceed -10 dB for more than 20 % "
        "of the time' is checked by reading the level the CDF reaches at 80 %: if that level is below -10 dB, the "
        "criterion is met.",
        action="After the run, open Results, pick the run and look at the I/N CDF.",
        page="results", target="doc_tabs",
        tip="Compare runs on the same plot to see the effect of one parameter at a time.")


def _scene_check(criterion: str) -> GuideStep:
    return GuideStep(
        "check", "Check the scenario in the 3D scene",
        "Look at what the engine built before running. The analysis map 'Victim I/N (engine, one snapshot)' is "
        "computed by the engine: at each point it moves the victim there, with its antenna, its channel model and "
        "the IMT power after power control, and returns I/N. At the victim's own position the value is exactly "
        f"the engine's. {criterion}",
        action="Press Show me to open the 3D scene; the View panel on the right lists the map and its notes.",
        page="preview", target="doc_tabs",
        tip="A grey 'unavailable' note explains why a map cannot be drawn, for example no overlap between bands.")


def _run(result: str = "the distribution (CDF) of I/N over all snapshots") -> GuideStep:
    return GuideStep(
        "run", "Validate and run",
        "Monte Carlo: every snapshot draws a new random drop (user positions, scheduling, pointing) and records "
        f"the interference. Results show {result}, which is what a criterion with a time percentage is compared "
        "against.",
        action="Press Validate (checks the scenario, estimates time and disk use), then Run.",
        target="workflow_strip",
        tip="Run a few hundred snapshots first to check the set-up, then the full number.")


# =========================================================================== ground receivers
def _es_antenna(pattern: str, keys: Tuple[str, ...], why: str) -> GuideStep:
    return GuideStep(
        "antenna", "Antenna pattern",
        "The receiving antenna decides how much interference it picks up from each direction: high gain in the "
        f"main beam, much lower in the side lobes. {why}",
        action="Apply the suggested pattern and type its parameters. The polar diagram at the top of the page is "
               "computed by the engine's antenna model and follows every change.",
        page=ES_ANT, keys=("single_earth_station.antenna.pattern",) + keys,
        apply=(("single_earth_station.antenna.pattern", pattern),),
        tip="'Gain & directivity maps...' on that page shows the full 2D pattern and its beamwidths.")


def _es_place(concept: str, keys: Tuple[str, ...], apply: Tuple[Tuple[str, Any], ...] = ()) -> GuideStep:
    return GuideStep(
        "pointing", "Location and pointing", concept,
        action="Set the location type, the antenna height and where the antenna points.",
        page=ES, keys=("single_earth_station.geometry.location.type", "single_earth_station.geometry.height") + keys,
        apply=apply,
        tip="'FIXED' places the station at x, y metres from the centre of the IMT network; 'FIXED_GEO' at a "
            "latitude and longitude.")


def _es_channel(model: str, why: str) -> GuideStep:
    return GuideStep(
        "channel", "Propagation channel",
        f"The model that turns distance and terrain into path loss between each IMT station and the victim. {why}",
        action="Apply the suggested model and fill in its parameters (they appear once the model is chosen).",
        page=ES_PROP, keys=("single_earth_station.channel_model",),
        apply=(("single_earth_station.channel_model", model),),
        tip="Free space (FSPL) ignores terrain and clutter: on long paths it overestimates the interference.")


_P452 = ("ITU-R P.452 predicts interference between stations on the Earth's surface: line of sight, diffraction "
         "over terrain, ducting and clutter at each end.")
_GEO_POINT = ("A receiving earth station looks at one geostationary satellite: a fixed site, a fixed azimuth and the "
              "elevation at which the satellite is seen from the site. A low elevation turns the main beam towards "
              "the horizon, where the IMT stations are, and makes the station much more sensitive.")
_GEO_KEYS = ("single_earth_station.geometry.azimuth.type", "single_earth_station.geometry.azimuth.fixed",
             "single_earth_station.geometry.elevation.type", "single_earth_station.geometry.elevation.fixed")
_GEO_APPLY = (("single_earth_station.geometry.azimuth.type", "FIXED"),
              ("single_earth_station.geometry.elevation.type", "FIXED"))
_CRIT = "Compare the I/N with the protection criterion of your study."


def _ant(block: str, *names: str) -> Tuple[str, ...]:
    return tuple(f"single_earth_station.antenna.{block}.{n}" for n in names)


def _es_guide(key, title, summary, glyph, overview, antenna, place, channel=("P452", _P452),
              criterion=_CRIT, what="the earth station", victim=None) -> Guide:
    p = "single_earth_station"
    path = ("IMT base stations or UEs", "Terrestrial path", victim or title.split(" (")[0])
    return Guide(key, title, "ground", summary, glyph, overview, path, (
        _intro(overview, path),
        _system("SINGLE_EARTH_STATION", "A receiver on the ground is a single earth station.",
                "Downlink studies the base stations' emissions, uplink the UEs'."),
        _band(p, ES, what),
        _imt_carrier(),
        _OVERLAP,
        _emissions(()),
        _receiver(p, ES, (f"{p}.adjacent_ch_reception", f"{p}.adjacent_ch_selectivity")),
        _es_antenna(*antenna),
        _es_place(*place),
        _es_channel(*channel),
        _imt_network(),
        _bs_antenna(),
        _bs_power(),
        _ue_power(),
        _scene_check(criterion),
        _snapshots(),
        _run(),
        _results(),
    ))


GROUND_GUIDES: Tuple[Guide, ...] = (
    _es_guide(
        "fss_es", "FSS earth station (space-to-Earth)",
        "A dish receiving a geostationary fixed-satellite downlink near an IMT network.", "mdi.satellite-uplink",
        "The fixed-satellite service (FSS) links fixed earth stations through satellites. Here the victim is the "
        "receiving earth station: a parabolic dish pointed at a geostationary satellite. The satellite signal "
        "arrives very weak, so even small IMT emissions in or next to its band can raise its noise floor.",
        ("ITU-R S.465", _ant("itu_r_s_465", "diameter", "frequency", "antenna_gain"),
         "ITU-R S.465 is the reference pattern of earth-station antennas for coordination and interference "
         "studies; ITU-R S.580 is the design objective of newer antennas (lower side lobes); ITU-R S.1855 is an "
         "alternative reference pattern for geostationary networks."),
        (_GEO_POINT, _GEO_KEYS, _GEO_APPLY), victim="FSS earth station"),
    _es_guide(
        "tvro", "TV receive-only earth station (TVRO)",
        "A satellite-TV dish in a city or a suburb.", "mdi.television-classic",
        "Receive-only FSS earth stations for television distribution or direct-to-home reception. They are many, "
        "cheap and often on rooftops in built-up areas, close to IMT base stations.",
        ("ITU-R S.465", _ant("itu_r_s_465", "diameter", "frequency", "antenna_gain"),
         "Use the earth-station reference pattern (ITU-R S.465 or S.580) with the dish diameter."),
        (_GEO_POINT, _GEO_KEYS, _GEO_APPLY),
        channel=("TVRO-URBAN", "TVRO-URBAN and TVRO-SUBURBAN are path-loss models derived for IMT-to-TVRO "
                               "coexistence studies in urban and suburban areas: choose the one that matches the "
                               "environment."), victim="TVRO dish"),
    _es_guide(
        "fs", "Fixed service (point-to-point link)",
        "The receiving end of a microwave radio-relay link.", "mdi.transmission-tower",
        "The fixed service (FS) carries point-to-point links between two towers, for backhaul or long-distance "
        "transport. Its antennas point close to the horizon, at the height of IMT base stations, so the main "
        "beam can look straight at an IMT site.",
        ("ITU-R F.699", _ant("itu_r_f_699", "diameter", "frequency", "antenna_gain"),
         "ITU-R F.699 is the peak-envelope pattern, meant for a single interferer. For the sum of many IMT stations "
         "ITU-R F.1245 (average side lobes, 'ITU-R F.1245_fs') is usually the right choice."),
        ("A fixed link points close to the horizon along its path: a fixed elevation near 0 degrees and the "
         "link's azimuth. If the direction of the link is not known, a uniform azimuth over 0 to 360 degrees "
         "averages over all directions.",
         ("single_earth_station.geometry.azimuth.type", "single_earth_station.geometry.elevation.type",
          "single_earth_station.geometry.elevation.fixed"),
         (("single_earth_station.geometry.elevation.type", "FIXED"),
          ("single_earth_station.geometry.elevation.fixed", 0.0))),
        criterion="ITU-R F.758 lists the interference criteria of fixed-service systems.",
        what="the fixed-link receiver", victim="FS receiver"),
    _es_guide(
        "metsat_es", "Meteorological-satellite earth station",
        "A ground station receiving data or images from a weather satellite.", "mdi.weather-partly-cloudy",
        "The meteorological-satellite service (MetSat) sends images and data from weather satellites to the "
        "ground stations of meteorological agencies. Losing that data affects forecasts and public safety, so "
        "these stations are often protected by coordination or exclusion zones.",
        ("ITU-R S.580", _ant("itu_r_s_580", "diameter", "frequency", "antenna_gain"),
         "A parabolic earth-station pattern (ITU-R S.580 or S.465) with the dish diameter of the station."),
        (_GEO_POINT + " For a weather satellite in low orbit, use the tracking set-up of the EESS guide.",
         _GEO_KEYS, _GEO_APPLY), victim="MetSat station"),
    _es_guide(
        "eess_es", "EESS / space-research earth station",
        "A ground station tracking a low-orbit Earth-observation satellite.", "mdi.earth",
        "Earth-exploration satellites (EESS) and space-research missions download their data while they pass over "
        "a ground station. The antenna tracks the satellite across the sky, so its pointing changes all the time.",
        ("ITU-R S.465", _ant("itu_r_s_465", "diameter", "frequency", "antenna_gain"),
         "A parabolic earth-station pattern with the station's dish; ITU-R SA.509 is the alternative for large "
         "space-research antennas."),
        ("The antenna follows a moving satellite, so model its pointing as random: a uniform azimuth over 0 to "
         "360 degrees and a uniform elevation between the minimum operational elevation and 90 degrees. Each "
         "snapshot then sees another pointing, as during real passes.",
         ("single_earth_station.geometry.azimuth.type", "single_earth_station.geometry.elevation.type",
          "single_earth_station.geometry.elevation.uniform_dist.min",
          "single_earth_station.geometry.elevation.uniform_dist.max"),
         (("single_earth_station.geometry.azimuth.type", "UNIFORM_DIST"),
          ("single_earth_station.geometry.elevation.type", "UNIFORM_DIST"))), victim="EESS station"),
    _es_guide(
        "ras", "Radio astronomy station",
        "A radio telescope observing in or next to an IMT band.", "mdi.telescope",
        "Radio astronomy (RAS) listens to extremely weak natural emissions from space, far below the noise of "
        "communication receivers. Its thresholds are much lower than those of other services, so RAS stations "
        "usually need large separation distances or radio-quiet zones.",
        ("ITU-R SA.509", _ant("itu_r_sa_509", "diameter", "frequency", "antenna_efficiency"),
         "ITU-R SA.509 is the reference pattern for radio-astronomy and space-research antennas."),
        ("A telescope observes the sky above a minimum elevation, in any azimuth. A fixed site with a uniform "
         "azimuth averages over observing directions.",
         ("single_earth_station.geometry.azimuth.type", "single_earth_station.geometry.elevation.type"),
         (("single_earth_station.geometry.azimuth.type", "UNIFORM_DIST"),)),
        criterion="ITU-R RA.769 gives the RAS threshold levels as a power or a power flux density (assuming 0 dBi "
                  "gain towards the interferer), not as I/N: convert before comparing.",
        what="the telescope", victim="Radio telescope"),
    _es_guide(
        "mss_ue", "MSS user terminal",
        "A handheld or portable terminal of a mobile-satellite system.", "mdi.cellphone-wireless",
        "Mobile-satellite terminals receive the satellite downlink with small low-gain antennas, often right next "
        "to IMT handsets and base stations.",
        ("HibleoX", ("single_earth_station.antenna.hibleo_x.frequency",),
         "HibleoX is a terminal pattern taken from the filing of an MSS system in the 2.5 GHz band; for other "
         "systems use OMNI with the terminal's gain."),
        ("A handheld terminal is somewhere among the IMT users: 'NETWORK' drops it at random anywhere in the "
         "network ('CELL' inside one cell), at hand height.",
         ("single_earth_station.geometry.location.network.min_dist_to_bs",),
         (("single_earth_station.geometry.location.type", "NETWORK"),)),
        what="the terminal", victim="MSS terminal"),
    _es_guide(
        "rnss", "RNSS receiver (satellite navigation)",
        "A navigation receiver on the ground with a low-gain antenna.", "mdi.crosshairs-gps",
        "Radionavigation-satellite (RNSS) receivers decode signals that arrive below the noise floor. Their nearly "
        "hemispherical antennas pick up interference from every direction, including nearby IMT stations.",
        ("OMNI", ("single_earth_station.antenna.gain",),
         "A navigation antenna is close to omnidirectional above the horizon: OMNI with the receiver's antenna "
         "gain."),
        ("Place the receiver where it is used: a fixed point, or dropped at random in the network ('NETWORK'), at "
         "the receiver's height.", ()),
        what="the navigation receiver", victim="RNSS receiver"),
)


# =========================================================================== satellite receivers
def _ss_guide(key, title, summary, glyph, overview, antenna, orbit, criterion=_CRIT, victim="") -> Guide:
    p = "single_space_station"
    pattern, pkeys, why = antenna
    concept, okeys = orbit
    path = ("IMT base stations or UEs", "Earth-space path", victim)
    return Guide(key, title, "space", summary, glyph, overview, path, (
                     _intro(overview, path),
                     _system("SINGLE_SPACE_STATION", "A receiver in orbit is a single space station.",
                             "Uplink studies the UEs' emissions, downlink the base stations' (their side lobes "
                             "towards the sky)."),
                     _band(p, SS, "the satellite"),
                     _imt_carrier(),
                     _OVERLAP,
                     _emissions((f"{p}.adjacent_ch_selectivity",)),
                     _receiver(p, SS),
                     GuideStep("antenna", "Satellite antenna",
                               "A satellite sees a large part of the Earth at once: every IMT station inside its "
                               f"footprint adds to the interference. {why}",
                               action="Apply the suggested pattern and type its parameters.",
                               page=SS_ANT, keys=(f"{p}.antenna.pattern",) + pkeys,
                               apply=((f"{p}.antenna.pattern", pattern),)),
                     GuideStep("orbit", "Orbit and pointing", concept,
                               action="Set the altitude and where the satellite points.",
                               page=SS, keys=(f"{p}.geometry.altitude",) + okeys,
                               tip="The footprint is drawn on the ground in the 3D scene."),
                     GuideStep("channel", "Propagation channel",
                               "ITU-R P.619 is the Earth-space interference model: free space plus atmospheric "
                               "gases, and building-entry and clutter loss at the IMT end.",
                               action="Apply P.619 and fill in its parameters (latitude and altitude of the IMT "
                                      "area, season).",
                               page=SS_PROP, keys=(f"{p}.channel_model",), apply=((f"{p}.channel_model", "P619"),)),
                     _imt_network(),
                     _bs_antenna(),
                     _bs_power(),
                     _ue_power(),
                     GuideStep("check", "Check the scenario in the 3D scene",
                               f"The scene shows the satellite, its footprint and the IMT network under it. "
                               f"{criterion}", action="Press Show me to open the 3D scene.", page="preview",
                               target="doc_tabs"),
                     _snapshots(),
                     _run(),
                     _results(),
                 ))


_SS_POINT = ("single_space_station.geometry.azimuth.type", "single_space_station.geometry.elevation.type")

SPACE_GUIDES: Tuple[Guide, ...] = (
    _ss_guide(
        "fss_ss", "FSS satellite receiver (Earth-to-space)",
        "A geostationary satellite receiving FSS uplinks over a region with IMT.", "mdi.satellite-variant",
        "The receiving side of FSS uplinks: a geostationary satellite whose beam covers a country or a region. "
        "Each IMT station is weak, but the satellite collects the sum of thousands of them.",
        ("ITU-R S.672", ("single_space_station.antenna.itu_r_s_672.antenna_gain",
                         "single_space_station.antenna.itu_r_s_672.antenna_3_dB_bw",
                         "single_space_station.antenna.itu_r_s_672.antenna_l_s"),
         "ITU-R S.672 is the pattern of geostationary FSS satellite antennas: peak gain, half-power beamwidth and "
         "near side-lobe level."),
        ("A geostationary satellite is 35 786 km above the equator (the default altitude). Point its beam at the "
         "IMT area or at a given latitude and longitude.", _SS_POINT), victim="FSS satellite"),
    _ss_guide(
        "eess_ss", "EESS satellite (passive or active sensor)",
        "A low-orbit Earth-observation satellite whose sensor looks at the IMT area.", "mdi.satellite",
        "Earth-exploration satellites measure the Earth: passive sensors (radiometers) listen to natural "
        "emissions, active sensors (radars) to their own echoes. Passive bands are protected because a "
        "measurement cannot be repeated or moved to another frequency.",
        ("OMNI", ("single_space_station.antenna.gain",),
         "The sensor patterns of ITU-R RS.1813 and RS.1861 are not available for this system type: use OMNI with "
         "the main-beam gain (a worst case) and state it in your study."),
        ("Type the orbit altitude and point the sensor at the IMT area.", _SS_POINT),
        criterion="ITU-R RS.2017 gives the interference criteria of passive sensors.", victim="EESS sensor"),
    _ss_guide(
        "mss_sat_rx", "MSS satellite receiver",
        "A mobile-satellite satellite receiving its terminals' uplinks.", "mdi.satellite-variant",
        "The uplink receiver of a mobile-satellite system, in a geostationary or a low orbit. Its spot beams cover "
        "cells on the ground; IMT stations under a beam add to the noise of that beam.",
        ("ITU-R-S.1528-LEO", ("single_space_station.antenna.itu_r_s_1528.antenna_gain",
                              "single_space_station.antenna.itu_r_s_1528.antenna_3_dB_bw",
                              "single_space_station.antenna.itu_r_s_1528.antenna_l_s"),
         "ITU-R S.1528 gives reference patterns of non-geostationary satellite antennas (the LEO variant, "
         "Section 1.2 or the Taylor model)."),
        ("Type the orbit altitude and point the beam at the IMT area.", _SS_POINT), victim="MSS satellite"),
)


# =========================================================================== interference into IMT
def _into_imt(system: str, tx_page: str, tx_keys: Tuple[str, ...]) -> Tuple[GuideStep, ...]:
    return (
        _system(system, "This system type only transmits: in SHARC it is the interferer and IMT is the victim.",
                "On the downlink the UEs are the victims, on the uplink the base stations."),
        GuideStep("role", "IMT is the victim",
                  "'Interfered With' tells the engine to measure the interference received by IMT and to compare it "
                  "with the IMT receiver noise (set by the IMT noise temperature). Without it the run has no "
                  "victim.", action="Apply the suggested setting and check the IMT noise temperature.",
                  page=SPECTRUM, keys=("imt.interfered_with", "imt.noise_temperature"),
                  apply=(("imt.interfered_with", True),)),
        GuideStep("tx", "Transmitter",
                  "The interferer's band, emitted power density and unwanted emissions (ACLR or spectral mask). The "
                  "power density over the bandwidth that overlaps the IMT carrier is what reaches IMT in-band.",
                  action="Type the frequency, bandwidth and power density of the system.",
                  page=tx_page, keys=tx_keys),
    )


INTO_IMT_GUIDES: Tuple[Guide, ...] = (
    Guide("haps", "HAPS platform into IMT", "into_imt", "A high-altitude platform station transmitting near IMT.",
          "mdi.airballoon",
          "High-altitude platform stations (HAPS) fly at 20 to 50 km (Radio Regulations No. 1.66A) and act as a "
          "very high base station or relay. Their emissions can reach IMT base stations and handsets over a wide "
          "area.",
          ("HAPS platform", "Slant path", "IMT base stations or UEs"),
          _into_imt("HAPS", HAPS, ("haps.frequency", "haps.bandwidth", "haps.eirp_density")) + (
              GuideStep("antenna", "Platform antenna",
                        "ITU-R F.1891 is the HAPS antenna pattern (peak gain and near side-lobe level); OMNI is a "
                        "simpler bound.", page=HAPS,
                        keys=("haps.antenna_pattern", "haps.antenna_gain", "haps.altitude"),
                        apply=(("haps.antenna_pattern", "ITU-R F.1891"),)),
              GuideStep("channel", "Propagation channel",
                        "P.619 for the slant path from the platform to the ground; 'SatelliteSimple' is free space "
                        "plus a fixed loss and clutter.", page=HAPS_PROP, keys=("haps.channel_model",),
                        apply=(("haps.channel_model", "P619"),)),
              _imt_network(), _bs_antenna(), _ue_power(), _run("the interference received by the IMT stations"))),
    Guide("mss_ss", "MSS satellite downlink into IMT", "into_imt",
          "A mobile-satellite downlink falling on an IMT network.", "mdi.satellite-variant",
          "A mobile-satellite system's spot beams illuminate cells on the ground. Where they fall on an IMT network, "
          "the satellite downlink adds to the noise of the IMT receivers.",
          ("MSS satellite", "Space-Earth path", "IMT base stations or UEs"),
          _into_imt("MSS_SS", MSS, ("mss_ss.frequency", "mss_ss.bandwidth", "mss_ss.tx_power_density")) + (
              GuideStep("antenna", "Satellite antenna",
                        "ITU-R S.1528 gives reference patterns of non-geostationary satellite antennas.",
                        page=MSS_ANT),
              GuideStep("channel", "Propagation channel", "ITU-R P.619 for the space-Earth path.", page=MSS_PROP,
                        keys=("mss_ss.channel_model",)),
              _imt_network(), _bs_antenna(), _ue_power(), _run("the interference received by the IMT stations"))),
    Guide("mss_d2d", "MSS direct-to-device into IMT", "into_imt",
          "A satellite constellation serving handsets directly, near an IMT network.", "mdi.cellphone-wireless",
          "Direct-to-device (D2D) constellations connect ordinary handsets to satellites in low orbit. The engine "
          "propagates the orbits, keeps the satellites that serve the area, points their beams on a service grid "
          "and sums their interference into IMT.",
          ("D2D constellation", "Space-Earth path", "IMT base stations or UEs"),
          _into_imt("MSS_D2D", D2D, ("mss_d2d.frequency", "mss_d2d.bandwidth", "mss_d2d.tx_power_density")) + (
              GuideStep("orbits", "Constellation",
                        "Orbital planes, satellites per plane, altitude and inclination; the activity conditions "
                        "keep only the satellites that serve the area; beam positioning chooses where each beam "
                        "points.", page=D2D,
                        keys=("mss_d2d.orbits", "mss_d2d.num_beams", "mss_d2d.beam_positioning.type")),
              GuideStep("antenna", "Beam pattern", "The pattern of each beam (ITU-R S.1528 variants).",
                        page=D2D_ANT),
              GuideStep("channel", "Propagation channel", "ITU-R P.619 for the space-Earth path.", page=D2D_PROP,
                        keys=("mss_d2d.channel_model",)),
              _imt_network(), _bs_antenna(), _ue_power(), _run("the interference received by the IMT stations"))),
)


# =========================================================================== IMT on satellites / platforms
IMT_SPACE_GUIDES: Tuple[Guide, ...] = (
    Guide("mss_dc", "IMT satellite network (MSS-DC)", "imt_space",
          "IMT base stations on satellites serving handsets directly.", "mdi.satellite-variant",
          "In the MSS-DC topology the IMT base stations are the satellites of a constellation (direct connectivity "
          "to IMT handsets). Their beams illuminate the ground and can interfere with a receiver there, such as an "
          "earth station.",
          ("IMT satellites", "Space-Earth path", "Earth station"),
          (
              _system("SINGLE_EARTH_STATION", "The receiver on the ground is a single earth station.",
                      "Downlink studies the satellites' emissions."),
              GuideStep("topology", "IMT topology: MSS-DC",
                        "Orbits, number of beams, beam radius, which satellites are active and where their beams "
                        "point (on a service grid, or at random angles from the sub-satellite point).",
                        action="Apply MSS_DC, then describe the constellation.", page=TOPO,
                        keys=("imt.topology.type", "imt.topology.mss_dc.orbits", "imt.topology.mss_dc.num_beams",
                              "imt.topology.mss_dc.beam_radius"),
                        apply=(("imt.topology.type", "MSS_DC"),)),
              GuideStep("bs", "Satellite antenna and power",
                        "The IMT base station is now a satellite: its antenna and power follow the satellite filing.",
                        page=BS_ANT),
              _band("single_earth_station", ES, "the earth station"),
              _receiver("single_earth_station", ES),
              GuideStep("channel", "Propagation channel",
                        "ITU-R P.619 for the space-Earth path between the satellites and the station.", page=ES_PROP,
                        keys=("single_earth_station.channel_model",),
                        apply=(("single_earth_station.channel_model", "P619"),)),
              _run(),
          )),
    Guide("ntn", "IMT on a high-altitude platform (NTN)", "imt_space",
          "An IMT base station carried by an airborne platform.", "mdi.airballoon-outline",
          "In the NTN topology one IMT base station flies on a platform and serves a ring of cells on the ground. "
          "Its beams look down, so its footprint is much larger than that of a terrestrial cell.",
          ("IMT platform", "Slant path", "Victim station"),
          (
              GuideStep("topology", "IMT topology: NTN",
                        "Platform height, cell radius and number of sectors set the footprint.",
                        action="Apply NTN, then describe the platform.", page=TOPO,
                        keys=("imt.topology.type", "imt.topology.ntn.bs_height", "imt.topology.ntn.cell_radius",
                              "imt.topology.ntn.num_sectors"),
                        apply=(("imt.topology.type", "NTN"),)),
              GuideStep("victim", "Choose the victim",
                        "The ground and satellite guides describe each victim: follow the system, band, receiver "
                        "and antenna steps of the one you study.", page=SIM, keys=("general.system",)),
              _run(),
          )),
)



# =========================================================================== application areas
def _area(key, title, summary, glyph, overview, steps, group="tools") -> Guide:
    return Guide(key, title, group, summary, glyph, overview, ("", "", ""), tuple(steps))


def _with_intro(g: Guide) -> Guide:
    """Every service guide opens with the picture of the study and closes with snapshots, run and results."""
    steps = list(g.steps)
    keys = [s.key for s in steps]
    if "intro" not in keys:
        steps.insert(0, _intro(g.overview, g.path))
    if "snapshots" not in keys and "run" in keys:
        steps.insert([s.key for s in steps].index("run"), _snapshots())
    if "results" not in keys:
        steps.append(_results())
    return replace(g, steps=tuple(steps))


SERVICE_GUIDES: Tuple[Guide, ...] = tuple(
    _with_intro(g) for g in GROUND_GUIDES + SPACE_GUIDES + INTO_IMT_GUIDES + IMT_SPACE_GUIDES)


AREA_GUIDES: Tuple[Guide, ...] = (
    # ----------------------------------------------------------------- first steps
    _area("first_run", "Your first simulation", "From an empty window to a result, in eight steps.",
          "mdi.rocket-launch-outline",
          "A complete pass through SHARC with the defaults: choose what to study, look at it, run a short "
          "simulation and read the result. Nothing here needs data of your own.", group="basics", steps=(
              GuideStep("start", "Start from a template or from scratch",
                        "The Start tab offers ready scenarios (templates) and recent projects. A template fills the "
                        "parameters of a typical study; 'Blank scenario' keeps the engine defaults.",
                        action="Look at the templates; you can come back to them at any time from the Start tab.",
                        page="start", target="doc_tabs"),
              GuideStep("system", "Choose what to study",
                        "Every study has two sides: the IMT network and one other system. 'System Under Study' "
                        "chooses the other system; the IMT link direction chooses which IMT stations transmit.",
                        action="Pick a system type, for example SINGLE_EARTH_STATION, and a link direction.",
                        page=SIM, keys=("general.system", "general.imt_link")),
              GuideStep("tree", "The tree now shows that system",
                        "Under Other system the tree shows the pages of the chosen system, with only the parameters "
                        "the engine reads for it. The guides for each service explain every one of them.",
                        target="scenario_tree"),
              GuideStep("short", "Make the first run short",
                        "A Monte Carlo run repeats the snapshot many times. For a first look a few hundred snapshots "
                        "are enough and finish quickly.",
                        action="Type 200 in Number of Snapshots.", page=SIM, keys=("general.num_snapshots",)),
              GuideStep("scene", "Look before you run",
                        "The 3D scene draws the network and the other system exactly as the engine builds them for "
                        "the first snapshot, with the I/N map computed by the engine when it applies.",
                        page="preview", target="doc_tabs"),
              GuideStep("validate", "Validate",
                        "Validate checks the whole scenario against the engine, lists problems with the page they "
                        "are on, and estimates the run time and the disk space.", target="workflow_strip"),
              GuideStep("run", "Run", "Run starts the simulation; the Jobs panel shows its progress and can queue "
                        "more runs.", target="workflow_strip"),
              GuideStep("results", "Read the result",
                        "Results lists your runs; pick one to see the distribution of the interference over the "
                        "snapshots.", page="results", target="doc_tabs"),
          )),
    _area("how_it_works", "How a SHARC simulation works", "The Monte Carlo chain behind every result.",
          "mdi.cog-transfer-outline",
          "SHARC does not compute one interference value: it repeats a random snapshot thousands of times and "
          "collects the statistics. Each step below is one link of the chain inside a snapshot.", group="basics",
          steps=(
              GuideStep("drop", "1. Drop the network",
                        "The topology places the base stations; the engine drops users at random in every cell and "
                        "decides which base stations are active (load probability).", page=TOPO,
                        keys=("imt.topology.type",)),
              GuideStep("schedule", "2. Schedule and point the beams",
                        "Each active base station serves a number of users and points one beam at each, so the "
                        "antenna pattern towards the victim changes from snapshot to snapshot.",
                        page="param:IMT network/User equipment", keys=("imt.ue.k",)),
              GuideStep("power", "3. Set the power",
                        "Downlink: the base-station power plus array gain, split among the served users. Uplink: "
                        "each user's open-loop power control.", page="param:IMT network/Base station",
                        keys=("imt.bs.conducted_power", "imt.bs.load_probability")),
              GuideStep("couple", "4. Couple each transmitter to the victim",
                        "For every IMT transmitter: transmit power + transmit antenna gain towards the victim - path "
                        "loss (the channel model) + victim antenna gain towards the transmitter - polarization and "
                        "other losses. That is the interference one station causes."),
              GuideStep("sum", "5. Add them up",
                        "The contributions of all transmitters are added as powers (in milliwatts, not in dB), in "
                        "band and, when enabled, in the adjacent channel. The total is divided by the victim's "
                        "noise to give I/N."),
              GuideStep("repeat", "6. Repeat and collect",
                        "The snapshot is repeated Number of Snapshots times with new random draws. The results are "
                        "the distributions of I and I/N over all snapshots.", page=SIM,
                        keys=("general.num_snapshots", "general.seed")),
          )),
    _area("tree", "Parameters and the scenario tree", "Find, edit and check any engine parameter.", "mdi.file-tree",
          "Every parameter the engine reads is in the tree, in the order a study is set up.", group="basics", steps=(
              GuideStep("tree", "The tree follows the study",
                        "Simulation, IMT network, Other system, Propagation and Data. A node only shows what the "
                        "engine reads for the current choices: change the system type or an antenna pattern and the "
                        "tree and the pages follow.", target="scenario_tree"),
              GuideStep("page", "A parameter page",
                        "One row per engine parameter, with its unit. Hover a row for the YAML key, the default and "
                        "the valid range. An invalid value turns red and is not used. Edited values are shown in "
                        "bold; 'Show advanced' reveals the rarely changed ones.", page=SIM, target="dock_properties"),
              GuideStep("edit", "Typing numbers",
                        "Number boxes take the arrow keys and the mouse wheel while focused (Shift x10, Ctrl x0.1). "
                        "Esc restores the previous value.", page=SIM, keys=("general.num_snapshots",)),
              GuideStep("search", "Find a parameter",
                        "The search box above the page filters the rows by name, YAML key or unit, including the "
                        "advanced ones.", page=SIM, target="dock_properties"),
          )),
    _area("projects", "Projects, templates and help", "Save your work and find help anywhere.",
          "mdi.folder-outline",
          "A project stores every value you set; templates start common studies; help explains each page.",
          group="basics", steps=(
              GuideStep("save", "Save and open projects",
                        "File > New Project, Open Project... and Save Project. A project keeps every edited value, "
                        "so a study can be reopened and rerun exactly.", target="__menubar__"),
              GuideStep("templates", "Templates",
                        "The Start tab lists templates for common studies; Open Recent reopens your last projects.",
                        page="start", target="doc_tabs"),
              GuideStep("help", "Help on every page",
                        "F1 explains the current page and each of its parameters. Help > Handbook covers the "
                        "concepts; Help > Getting started guides opens this menu again.", target="__menubar__"),
          )),
    # ----------------------------------------------------------------- concepts
    _area("cochannel", "Co-channel and adjacent-channel interference", "How the bands decide what gets through.",
          "mdi.sine-wave",
          "Interference reaches the victim in two ways: IMT power inside the victim band (co-channel) and IMT power "
          "next to it that leaks in (adjacent channel). SHARC computes them separately.", group="concepts", steps=(
              GuideStep("bands", "Two bands",
                        "The IMT carrier and the victim band. Their overlap is what is co-channel.", page=SPECTRUM,
                        keys=("imt.frequency", "imt.bandwidth")),
              GuideStep("switches", "Choose what to compute",
                        "Enable Co-Channel and Enable Adjacent Channel switch each part on. A study of a victim in "
                        "the next band only needs the adjacent part.", page=SIM,
                        keys=("general.enable_cochannel", "general.enable_adjacent_channel")),
              GuideStep("aclr", "The transmitter leaks",
                        "ACLR: power leaked into the adjacent band, in dB below the in-band power. A spectral mask "
                        "describes the same leak frequency by frequency (IMT-2020 or 3GPP E-UTRA masks).",
                        page=SPECTRUM, keys=("imt.adjacent_ch_emissions", "imt.spectral_mask",
                                             "imt.bs.adjacent_ch_leak_ratio")),
              GuideStep("acs", "The receiver lets some in",
                        "ACS: how much the victim's filter attenuates a signal in the next band. The engine adds the "
                        "leaked emission and the power let in by the limited selectivity, as powers.", page=ES,
                        keys=("single_earth_station.adjacent_ch_reception",
                              "single_earth_station.adjacent_ch_selectivity")),
          )),
    _area("imt_network", "The IMT network model", "Topologies, cells, sectors and users.", "mdi.hexagon-multiple",
          "The IMT side of every study: where the base stations are and who they serve.", group="concepts", steps=(
              GuideStep("topology", "Topology",
                        "MACROCELL: a hexagonal grid of three-sector sites. HOTSPOT: small cells inside macro cells. "
                        "INDOOR: an indoor deployment. SINGLE_BS: one site. MACRO_COUNTRIES: sites over whole "
                        "countries. NTN and MSS_DC: base stations on platforms or satellites.", page=TOPO,
                        keys=("imt.topology.type",)),
              GuideStep("geometry", "Distances",
                        "The inter-site distance sets the cell size and the density of interferers; clusters and "
                        "wrap-around avoid edge effects in a finite grid.", page=TOPO,
                        keys=("imt.topology.macrocell.intersite_distance", "imt.topology.macrocell.num_clusters")),
              GuideStep("users", "Users",
                        "Scheduled users per base station, how they are distributed and the share of indoor users "
                        "(they add building-entry loss on paths to the outside).",
                        page="param:IMT network/User equipment",
                        keys=("imt.ue.k", "imt.ue.distribution_type", "imt.ue.indoor_percent")),
              GuideStep("real", "Real sites",
                        "Instead of a synthetic grid, a database of real base stations can be loaded under Data.",
                        page="param:Data/Station database", target="dock_properties"),
          )),
    _area("power", "Power control and network load", "Why the emitted power is not a fixed number.",
          "mdi.flash-outline",
          "The power that reaches the victim depends on how the network uses it: load, scheduling and power "
          "control.", group="concepts", steps=(
              GuideStep("load", "Network load",
                        "Load probability: the chance that a base station transmits in a snapshot. Aggregate "
                        "interference scales almost directly with it.", page="param:IMT network/Base station",
                        keys=("imt.bs.load_probability",)),
              GuideStep("dl", "Downlink power",
                        "Conducted power plus the array gain, split equally among the users served by the sector "
                        "(one beam each).", page="param:IMT network/Base station", keys=("imt.bs.conducted_power",)),
              GuideStep("ul", "Uplink power control",
                        "P = min(Pcmax, P0 + 10 log10(M) + alpha x path loss): users with a weak path to their base "
                        "station transmit more, up to Pcmax; the dynamic range limits how low they go.",
                        page="param:IMT network/User equipment",
                        keys=("imt.ue.tx_power_control", "imt.ue.p_o_pusch", "imt.ue.alpha", "imt.ue.p_cmax",
                              "imt.ue.power_dynamic_range")),
          )),
    _area("antennas", "Antenna patterns", "See and check every antenna the engine will use.", "mdi.antenna",
          "Antenna gain towards the other side is often the largest single term of the link budget.",
          group="concepts", steps=(
              GuideStep("array", "Base-station array",
                        "Rows x columns of elements; each element follows its own pattern (ITU-R M.2101 by default). "
                        "The polar diagram shows the cuts, the peak gain and the -3 dB beamwidths, recomputed on "
                        "every change.", page=BS_ANT,
                        keys=("imt.bs.antenna.array.n_rows", "imt.bs.antenna.array.n_columns",
                              "imt.bs.antenna.array.element_pattern")),
              GuideStep("tilt", "Downtilt",
                        "Mechanical downtilt turns the whole array towards the ground: less power at the horizon, "
                        "where terrestrial victims are.", page=BS_ANT, keys=("imt.bs.antenna.array.downtilt",)),
              GuideStep("maps", "Gain and directivity maps",
                        "'Gain & directivity maps...' opens the full 2D gain map of the same antenna.", page=BS_ANT,
                        target="dock_properties"),
              GuideStep("other", "The other system's antenna",
                        "Earth-station and satellite antennas use ITU-R reference patterns (S.465, S.580, F.699, "
                        "SA.509, S.672, S.1528...) with the same diagram.", page=ES_ANT,
                        keys=("single_earth_station.antenna.pattern",)),
          )),
    _area("propagation", "Propagation models", "Which channel model each path uses.", "mdi.signal-distance-variant",
          "Each kind of path has its own model: between IMT stations, and between IMT and the other system.",
          group="concepts", steps=(
              GuideStep("imt", "Between IMT stations",
                        "The model of the IMT network itself (serving links, uplink power control): UMa, UMi and "
                        "the other 3GPP-style models, with shadowing.", page=IMT_PROP,
                        keys=("imt.channel_model", "imt.shadowing")),
              GuideStep("es", "Towards a station on the ground",
                        "Terrestrial paths: ITU-R P.452 (terrain, diffraction, ducting, clutter), TerrestrialSimple, "
                        "the TVRO models for rooftop dishes, or free space as a bound.", page=ES_PROP,
                        keys=("single_earth_station.channel_model",)),
              GuideStep("ss", "Towards a satellite",
                        "Earth-space paths: ITU-R P.619 (free space, atmospheric gases, building entry and clutter "
                        "at the ground end) or free space.", page=SS_PROP,
                        keys=("single_space_station.channel_model",)),
          )),
    _area("results_lesson", "Results and protection criteria", "Turn a distribution into a yes or no.",
          "mdi.chart-bell-curve-cumulative",
          "A criterion says how much interference is tolerable and for how much of the time; the CDF of the run "
          "answers it.", group="concepts", steps=(
              GuideStep("cdf", "The CDF",
                        "For every interference level, the fraction of snapshots below it. The median is the level "
                        "at 50 %; the tail (99 %, 99.9 %) holds the rare, strong events.", page="results",
                        target="doc_tabs"),
              GuideStep("long", "Long-term criteria",
                        "A level not to be exceeded for more than a large share of the time (for example 20 %): read "
                        "the CDF at 80 % and compare.", page="results", target="doc_tabs"),
              GuideStep("short", "Short-term criteria",
                        "A level not to be exceeded for more than a small share of the time: read far into the tail, "
                        "which needs many snapshots to be reliable.", page=SIM, keys=("general.num_snapshots",)),
          )),
    # ----------------------------------------------------------------- tools
    _area("database", "Real base stations", "Use a base-station database instead of a synthetic grid.",
          "mdi.database", "Run the study on real sites.", steps=(
              GuideStep("db", "Station database", "Point the engine to the database file and its options.",
                        page="param:Data/Station database", target="dock_properties"),
              GuideStep("explorer", "Database explorer",
                        "Load the file, check its contents and switch stations on or off; the original file is never "
                        "modified.", page="database", target="dock_properties"),
          )),
    _area("terrain", "Terrain and map layers", "Terrain heights, land cover and the base map.", "mdi.terrain",
          "Terrain matters for terrestrial paths: hills block or diffract the interference.", steps=(
              GuideStep("mesh", "Terrain used by the engine", "The terrain data the propagation models read.",
                        page="param:Data/Terrain mesh", target="dock_properties"),
              GuideStep("layers", "Map layers", "What the 3D scene draws: terrain relief, land cover, base map.",
                        page="terrain", target="dock_properties"),
          )),
    _area("preview", "3D scene and analysis maps", "Read the scenario before running it.", "mdi.earth",
          "The 3D scene is built by the engine with the seed of the first snapshot of a run.", steps=(
              GuideStep("scene", "The 3D scene",
                        "Base stations, sectors, user equipment and the other system, placed by the engine. Drag to "
                        "rotate, scroll to zoom.", page="preview", target="doc_tabs"),
              GuideStep("panel", "View panel",
                        "Lists only what this scenario has: analysis maps, layers, overlays and tools. The I/N map is "
                        "computed by the engine; its notes say which channel and antennas were used.",
                        page="preview", target="dock_view"),
          )),
    _area("run", "Run, remote run and results", "Validate, run locally or on a server, read the results.",
          "mdi.play-circle-outline", "From a checked scenario to plots.", steps=(
              GuideStep("strip", "Workflow", "Setup, Validate, Run, Results: the strip follows where you are.",
                        target="workflow_strip"),
              GuideStep("ssh", "Remote server", "Run long studies on a remote machine over SSH.", page="ssh",
                        target="dock_properties"),
              GuideStep("results", "Results", "The distributions of I/N and the other outputs of each run.",
                        page="results", target="doc_tabs"),
          )),
)

ALL_GUIDES: Tuple[Guide, ...] = SERVICE_GUIDES + AREA_GUIDES


def find_guide(key: str) -> Optional[Guide]:
    return next((g for g in ALL_GUIDES if g.key == key), None)


def guides_in(group: str) -> Tuple[Guide, ...]:
    return tuple(g for g in ALL_GUIDES if g.group == group)
