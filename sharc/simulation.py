# -*- coding: utf-8 -*-
"""
Created on Wed Jan 11 19:04:03 2017

@author: edgar
"""

from abc import ABC, abstractmethod
from contextlib import contextmanager
from sharc.support.observable import Observable
from sharc.propagation.propagation_building_entry_loss import PropagationBuildingEntryLoss
from sharc.antenna.antenna_beamforming_wifi import AntennaBeamformingWifi
from sharc.support.sharc_utils import wrap2_180

import numpy as np
import math
import sys
import matplotlib.pyplot as plt

from sharc.support.enumerations import StationType
from sharc.topology.topology_factory import TopologyFactory
from sharc.support.sharc_geom import GeometryConverter
from sharc.parameters.parameters import Parameters
from sharc.parameters.constants import BOLTZMANN_CONSTANT
from sharc.station_manager import StationManager
from sharc.results import Results
from sharc.support.interference_environment import (
    InterferenceEnvironmentCollector, record_environment,
)
from sharc.propagation.propagation_factory import PropagationFactory
from sharc.topology.topology_indoor import TopologyIndoor

class Simulation(ABC, Observable):
    """
    Abstract base class for running a simulation in the SHARC framework.

    This class manages the simulation parameters, system selection, and provides the interface for simulation execution and result handling.
    """

    def __init__(self, parameters: Parameters, parameter_file: str):
        ABC.__init__(self)
        Observable.__init__(self)

        self._acs_warned = False  # Flag to avoid multiple ACS warnings

        self.parameters = parameters
        self.parameters_filename = parameter_file
        self.environment_collector = None

        if self.parameters.general.system == "METSAT_SS":
            self.param_system = self.parameters.metsat_ss
        elif self.parameters.general.system == "EESS_SS":
            self.param_system = self.parameters.eess_ss
        elif self.parameters.general.system == "SINGLE_EARTH_STATION":
            self.param_system = self.parameters.single_earth_station
        elif self.parameters.general.system == "SINGLE_SPACE_STATION":
            self.param_system = self.parameters.single_space_station
        elif self.parameters.general.system == "FSS_SS":
            self.param_system = self.parameters.fss_ss
        elif self.parameters.general.system == "FSS_ES":
            self.param_system = self.parameters.fss_es
        elif self.parameters.general.system == "FS":
            self.param_system = self.parameters.fs
        elif self.parameters.general.system == "HAPS":
            self.param_system = self.parameters.haps
        elif self.parameters.general.system == "RNS":
            self.param_system = self.parameters.rns
        elif self.parameters.general.system == "RAS":
            self.param_system = self.parameters.ras
        elif self.parameters.general.system == "MSS_SS":
            self.param_system = self.parameters.mss_ss
        elif self.parameters.general.system == "MSS_D2D":
            self.param_system = self.parameters.mss_d2d
        elif self.parameters.general.system == "WIFI":
            self.param_system = self.parameters.wifi
        else:
            sys.stderr.write(
                "ERROR\nInvalid system: " +
                self.parameters.general.system,
            )
            sys.exit(1)

        self.wrap_around_enabled = False
        if self.parameters.imt.topology.type == "MACROCELL":
            self.wrap_around_enabled = self.parameters.imt.topology.macrocell.wrap_around \
                and self.parameters.imt.topology.macrocell.num_clusters == 1
        if self.parameters.imt.topology.type == "HOTSPOT":
            self.wrap_around_enabled = self.parameters.imt.topology.hotspot.wrap_around \
                and self.parameters.imt.topology.hotspot.num_clusters == 1

        self.co_channel = self.parameters.general.enable_cochannel
        self.adjacent_channel = self.parameters.general.enable_adjacent_channel

        geometry_converter = GeometryConverter()

        if self.parameters.imt.topology.central_latitude is not None:
            geometry_converter.set_reference(
                self.parameters.imt.topology.central_latitude,
                self.parameters.imt.topology.central_longitude,
                self.parameters.imt.topology.central_altitude,
            )

        self.geometry_converter = geometry_converter

        self.topology = TopologyFactory.createTopology(
            self.parameters,
            geometry_converter
        )

        self.bs_power_gain = 0
        self.ue_power_gain = 0

        self.ap_power_gain = 0
        self.sta_power_gain = 0

        self.imt_bs_antenna_gain = list()
        self.imt_ue_antenna_gain = list()
        self.system_imt_antenna_gain = list()
        self.imt_system_antenna_gain = list()
        self.imt_system_antenna_gain_adjacent = list()
        self.imt_system_path_loss = list()
        self.imt_system_build_entry_loss = list()
        self.imt_system_diffraction_loss = list()

        self.path_loss_imt = np.empty(0)
        self.coupling_loss_imt = np.empty(0)
        self.coupling_loss_imt_system = np.empty(0)
        self.coupling_loss_imt_system_adjacent = np.empty(0)

        self.bs_to_ue_d_2D = np.empty(0)
        self.bs_to_ue_d_3D = np.empty(0)
        self.bs_to_ue_phi = np.empty(0)
        self.bs_to_ue_theta = np.empty(0)
        self.bs_to_ue_beam_rbs = np.empty(0)


        self.ue = np.empty(0)
        self.bs = np.empty(0)
        
        self.system = np.empty(0)

        self.link = dict()

        self.num_rb_per_bs = 0
        self.num_rb_per_ue = 0

        self.num_rb_per_ap = 0
        self.num_rb_per_sta = 0

        self.results = None

        imt_min_freq = self.parameters.imt.frequency - self.parameters.imt.bandwidth / 2
        imt_max_freq = self.parameters.imt.frequency + self.parameters.imt.bandwidth / 2
        system_min_freq = self.param_system.frequency - self.param_system.bandwidth / 2
        system_max_freq = self.param_system.frequency + self.param_system.bandwidth / 2

        max_min_freq = np.maximum(imt_min_freq, system_min_freq)
        min_max_freq = np.minimum(imt_max_freq, system_max_freq)

        self.overlapping_bandwidth = min_max_freq - max_min_freq
        if self.overlapping_bandwidth < 0:
            self.overlapping_bandwidth = 0

        if (self.overlapping_bandwidth == self.param_system.bandwidth and not self.parameters.imt.interfered_with) or (
                self.overlapping_bandwidth == self.parameters.imt.bandwidth and self.parameters.imt.interfered_with):
            pass
            #self.adjacent_channel = False

        if not self.co_channel and not self.adjacent_channel:
            raise ValueError(
                "Both co_channel and adjacent_channel can't be false")


        random_number_gen = np.random.RandomState(self.parameters.general.seed)
        self.propagation_imt = PropagationFactory.create_propagation(
            self.parameters.imt.channel_model,
            self.parameters,
            self.parameters.imt,
            random_number_gen,
        )
        self.propagation_system = PropagationFactory.create_propagation(
            self.param_system.channel_model,
            self.parameters,
            self.param_system,
            random_number_gen,
        )
        # Optional building entry loss on IMT links of indoor UEs.
        self.imt_indoor_bel = None
        if getattr(self.parameters.imt.ue, "indoor_bel", False):
            self.imt_indoor_bel = PropagationBuildingEntryLoss(random_number_gen)


    def add_observer_list(self, observers: list):
        """
        Add a list of observers to the simulation.

        Args:
            observers (list): List of observer objects to add.
        """
        for o in observers:
            self.add_observer(o)

    def initialize_wifi(self, *args, **kwargs):
        if self.param_system.topology.type == "HOTSPOT":
            from sharc.topology.topology_hotspot import TopologyHotspot
            self.system_topology = TopologyHotspot(self.param_system.topology.hotspot,
                                                self.param_system.topology.hotspot.intersite_distance,
                                                self.param_system.topology.hotspot.num_clusters)
        elif self.param_system.topology.type == "INDOOR_BUILDING":
            from sharc.topology.topology_indoor_building import TopologyIndoorBuilding
            self.system_topology = TopologyIndoorBuilding(self.param_system.topology.indoor, self.topology)
        
        else:
            raise ValueError("Invalid system topology type")

        self.system_topology.calculate_coordinates()

        num_ap = self.system_topology.num_base_stations
        num_sta = num_ap * self.parameters.wifi.sta.k * self.parameters.wifi.sta.k_m
        num_bs = self.topology.num_base_stations
        num_ue = num_bs * self.parameters.imt.ue.k * self.parameters.imt.ue.k_m

        # or antenna itself
        '''if self.parameters.wifi.ap.antenna.pattern == "ARRAY":
            self.ap_power_gain = 10 * math.log10(
                self.parameters.wifi.ap.antenna.array.n_rows *
                self.parameters.wifi.ap.antenna.array.n_columns,
            )
            self.sta_power_gain = 10 * math.log10(
                self.parameters.wifi.sta.antenna.array.n_rows *
                self.parameters.wifi.sta.antenna.array.n_columns,
            )
        else:
            self.ap_power_gain = 0
            self.sta_power_gain = 0'''


        self.wifi_ap_antenna_gain = list()
        self.wifi_sta_antenna_gain = list()
        self.path_loss_wifi = np.empty([num_ap, num_sta])

        '''self.coupling_loss_imt_wifi_ap = np.empty(num_ue)
        self.coupling_loss_imt_wifi_sta = np.empty(num_ue)
        self.coupling_loss_imt_wifi_ap_adjacent = np.empty(num_ue)
        self.coupling_loss_imt_wifi_sta_adjacent = np.empty(num_ue)'''

        self.ap_to_sta_phi = np.empty([num_ap, num_sta])
        self.ap_to_sta_theta = np.empty([num_ap, num_sta])
        self.ap_to_sta_beam_rbs = -1.0 * np.ones(num_sta, dtype=int)
        
        self.ap_to_bs_phi = np.empty([num_ap, num_bs])
        self.ap_to_bs_theta = np.empty([num_ap, num_bs])
        self.ap_to_bs_beam_rbs = -1.0 * np.ones(num_ue, dtype=int)

        self.bs_to_ap_phi = np.empty([num_bs, num_ap])
        self.bs_to_ap_theta = np.empty([num_bs, num_ap])
        self.bs_to_ap_beam_rbs = -1.0 * np.ones(num_ap, dtype=int)

        self.sta_to_bs_phi = np.empty([num_sta, num_bs])
        self.sta_to_bs_theta = np.empty([num_sta, num_bs])
        self.sta_to_bs_beam_rbs = -1.0 * np.ones(num_ue, dtype=int)

        self.bs_to_sta_phi = np.empty([num_bs, num_sta])
        self.bs_to_sta_theta = np.empty([num_bs, num_sta])
        self.bs_to_sta_beam_rbs = -1.0 * np.ones(num_sta, dtype=int)

        self.ap_to_ue_phi = np.empty([num_ap, num_ue])
        self.ap_to_ue_theta = np.empty([num_ap, num_ue])
        self.ap_to_ue_beam_rbs = -1.0 * np.ones(num_ue, dtype=int)

        self.ap = np.empty(num_ap)
        self.sta = np.empty(num_sta)

        self.wifi_link = dict([(ap, list()) for ap in range(num_ap)])

        self.num_rb_per_ap = math.trunc(
            (1 - self.parameters.wifi.guard_band_ratio) *
            self.parameters.wifi.bandwidth / self.parameters.wifi.rb_bandwidth,
        )
        # calculates the number of RB per UE on a given BS
        self.num_rb_per_sta = math.trunc(
            self.num_rb_per_ap / self.parameters.wifi.sta.k,
        )

    def initialize_topology_dependant_variables(self):
        """
        Initialize or re-initialize topology-dependent variables.

        This method can be called on every snapshot to re-initialize variables, but is typically used on demand.
        """
        num_bs = self.topology.num_base_stations
        num_ue = num_bs * self.parameters.imt.ue.k * self.parameters.imt.ue.k_m

        # TODO: remove this from here and put it inside the parameter eval
        # or antenna itself
        if self.parameters.imt.bs.antenna.pattern == "ARRAY":
            if self.parameters.imt.bs.antenna.array.dual_polarization:
                polarization_factor = 2
            else:
                polarization_factor = 1
            self.bs_power_gain = 10 * math.log10(polarization_factor *
                self.parameters.imt.bs.antenna.array.n_rows *
                self.parameters.imt.bs.antenna.array.n_columns,
            )
            self.ue_power_gain = 10 * math.log10(
                self.parameters.imt.ue.antenna.array.n_rows *
                self.parameters.imt.ue.antenna.array.n_columns,
            )
            #self.ue_power_gain = -4
        else:
            self.bs_power_gain = 0
            self.ue_power_gain = 0

        self.imt_bs_antenna_gain = list()
        self.imt_ue_antenna_gain = list()
        self.path_loss_imt = np.empty([num_bs, num_ue])
        self.coupling_loss_imt = np.empty([num_bs, num_ue])
        self.coupling_loss_imt_system = np.empty(num_ue)
        self.bs_to_ue_phi = np.empty([num_bs, num_ue])
        self.bs_to_ue_theta = np.empty([num_bs, num_ue])
        self.bs_to_ue_beam_rbs = -1.0 * np.ones(num_ue, dtype=int)

        self.ue = np.empty(num_ue)
        self.bs = np.empty(num_bs)

        # this attribute indicates the list of UE's that are connected to each
        # base station. The position the the list indicates the resource block
        # group that is allocated to the given UE
        self.link = dict([(bs, list()) for bs in range(num_bs)])


    def initialize(self, *args, **kwargs):
        """
        This method is executed only once to initialize the simulation variables.
        """

        self.topology.calculate_coordinates()

        self.initialize_topology_dependant_variables()

        self.system = np.empty(1)

        # calculates the number of RB per BS
        self.num_rb_per_bs = math.trunc(
            (1 - self.parameters.imt.guard_band_ratio) *
            self.parameters.imt.bandwidth / self.parameters.imt.rb_bandwidth,
        )
        # calculates the number of RB per UE on a given BS
        self.num_rb_per_ue = math.trunc(
            self.num_rb_per_bs / self.parameters.imt.ue.k,
        )

        self.results = Results().prepare_to_write(
            self.parameters_filename,
            self.parameters.general.overwrite_output,
            self.parameters.general.output_dir,
            self.parameters.general.output_dir_prefix,
        )
        collect_distance = getattr(self.parameters.general, "collect_interference_by_distance", False)
        if (self.parameters.general.system == "WIFI" and
                (getattr(self.parameters.general, "collect_interference_by_environment", False) or collect_distance)):
            self.environment_collector = InterferenceEnvironmentCollector(
                self.parameters.general.imt_link,
                distance_output_directory=self.results.output_directory if collect_distance else None)

        if hasattr(self.param_system, "polarization_loss"):
            if self.param_system.polarization_loss is not None:
                # if polarization loss is defined, use it
                # otherwise, raise an error.
                self.polarization_loss = self.param_system.polarization_loss
            else:
                raise ValueError(
                    "Polarization loss is not initialized in the system parameters. "
                    "Please initialized it in the system parameters file.")
        else:
            raise ValueError(
                "Polarization loss is not defined in the system parameters. "
                "Please define it in the system parameters file."
            )

    def finalize(self, *args, **kwargs):
        """
        Finalizes the simulation (collect final results, etc...)
        """
        snapshot_number = kwargs["snapshot_number"]
        self.results.write_files(snapshot_number)
        if getattr(self, "environment_collector", None) is not None:
            self.environment_collector.flush(self.results.output_directory)

                
    def _calculate_coupling_loss_system_imt_uncached(
        self,
        system_station: StationManager,
        imt_station: StationManager,
        is_co_channel=True,
    ) -> np.array:
        """
        Calculates the coupling loss (path loss + antenna gains + other losses) between
        a system station and an IMT station.

        Returns an numpy array with system_station.size X imt_station.size with coupling loss
        values.

        Parameters
        ----------
        system_station : StationManager
            A StationManager object with system stations
        imt_station : StationManager
            A StationManager object with IMT stations
        is_co_channel : bool, optional
            Whether the interference analysis is co-channel or not, by default True

        Returns
        -------
        np.array
            Returns an numpy array with system_station.size X imt_station.size with coupling loss
            values.
        """
        # Set the frequency and other parameters for the propagation model
        if self.parameters.imt.interfered_with:
            freq = float(self.param_system.frequency)
        else:
            freq = float(self.parameters.imt.frequency)

        # Calculate the antenna gains of the IMT station with respect to the
        # system's station
        if imt_station.station_type is StationType.IMT_UE:
            # define antenna gains
            gain_sys_to_imt = self.calculate_gains(system_station, imt_station)
            gain_imt_to_sys = np.transpose(
                self.calculate_gains(
                    imt_station,
                    system_station,
                    is_co_channel))
            additional_loss = self.parameters.imt.ue.ohmic_loss \
                + self.parameters.imt.ue.body_loss \
                + self.polarization_loss
            
        elif imt_station.station_type is StationType.IMT_BS:
            # define antenna gains
            # repeat for each BS beam
           
            if self.parameters.general.system == "WIFI":
                gain_sys_to_imt = np.repeat(self.calculate_gains(system_station, imt_station), self.parameters.imt.ue.k, 1)
                gain_imt_to_sys = np.transpose(
                    self.calculate_gains(
                        imt_station, system_station, is_co_channel,
                    ))
                

            else:
                gain_sys_to_imt = np.repeat(
                    self.calculate_gains(system_station, imt_station),
                    self.parameters.imt.ue.k, 1,
                )
                gain_imt_to_sys = np.transpose(
                    self.calculate_gains(
                        imt_station, system_station, is_co_channel,
                    ),
                )
            additional_loss = self.parameters.imt.bs.ohmic_loss \
                + self.polarization_loss 
                
        else:
            # should never reach this line
            return ValueError(
                f"Invalid IMT StationType! {
                    imt_station.station_type}")

        # TODO: this performance betterment doesn't work when one of the stations is IMT_BS
        # so do something that works for it
        # # Calculate the path loss based on the propagation model only for active stations
        # actv_sys = copy_active_stations(system_station)
        # actv_imt = copy_active_stations(imt_station)
        # path_loss = np.zeros((system_station.num_stations, imt_station.num_stations))
        # actv_path_loss = self.propagation_system.get_loss(
        #     self.parameters,
        #     freq,
        #     actv_sys,
        #     actv_imt,
        #     gain_sys_to_imt,
        #     gain_imt_to_sys,
        # )
        # path_loss[np.ix_(system_station.active, imt_station.active)] = actv_path_loss

        path_loss = self.propagation_system.get_loss(
            self.parameters,
            freq,
            system_station,
            imt_station,
            gain_sys_to_imt,
            gain_imt_to_sys,
        )

        # Store antenna gains and path loss samples
        if self.param_system.channel_model == "HDFSS":
            self.imt_system_build_entry_loss = path_loss[1]
            self.imt_system_diffraction_loss = path_loss[2]
            path_loss = path_loss[0]

        if imt_station.station_type is StationType.IMT_UE:
            self.imt_system_path_loss = path_loss
        else:
            # Repeat for each BS beam
            self.imt_system_path_loss = np.repeat(
                path_loss, self.parameters.imt.ue.k, 1,
            )

        self.system_imt_antenna_gain = gain_sys_to_imt

        if is_co_channel:
            self.imt_system_antenna_gain = gain_imt_to_sys
        else:
            self.imt_system_antenna_gain_adjacent = gain_imt_to_sys

        # calculate coupling loss
        coupling_loss = \
            self.imt_system_path_loss - self.system_imt_antenna_gain - gain_imt_to_sys + additional_loss

        if system_station.station_type is StationType.WIFI_APS:
            self.imt_ap_path_loss = self.imt_system_path_loss
            if is_co_channel:
                self.imt_ap_antenna_gain = gain_imt_to_sys
            else:
                self.imt_ap_antenna_gain_adjacent = self.imt_system_antenna_gain_adjacent 
            
            self.ap_imt_antenna_gain = self.system_imt_antenna_gain
        elif system_station.station_type is StationType.WIFI_STA:
            self.imt_sta_path_loss = self.imt_system_path_loss
            if is_co_channel:
                self.imt_sta_antenna_gain = gain_imt_to_sys
            else:
                self.imt_sta_antenna_gain_adjacent = self.imt_system_antenna_gain_adjacent
    
            self.sta_imt_antenna_gain = self.system_imt_antenna_gain

        # Simulator expects imt_stations x system_stations shape
        return np.transpose(coupling_loss)

    def calculate_intra_imt_coupling_loss(
        self,
        imt_ue_station: StationManager,
        imt_bs_station: StationManager,
    ) -> np.array:
        """
        Calculates the coupling loss (path loss + antenna gains + other losses) between
        a IMT stations (UE and BS).

        Returns an numpy array with imt_bs_station.size X imt_ue_station.size with coupling loss
        values.

        Parameters
        ----------
        system_station : StationManager
            A StationManager object representins IMT_UE stations
        imt_station : StationManager
            A StationManager object representins IMT_BS stations
        is_co_channel : bool, optional
            Whether the interference analysis is co-channel or not, by default True.
            This parameter is ignored. It's keeped to maintein method interface.

        Returns
        -------
        np.array
            Returns an numpy array with imt_bs_station.size X imt_ue_station.size with coupling loss
            values.
        """
        # Calculate the antenna gains

        ant_gain_bs_to_ue = self.calculate_gains(
            imt_bs_station, imt_ue_station,
        )
        ant_gain_ue_to_bs = self.calculate_gains(
            imt_ue_station, imt_bs_station,
        )

        # Calculate the path loss between IMT stations. Primarly used for UL
        # power control.

        # Note on the array dimentions for coupling loss calculations:
        # The function get_loss returns an array station_a x station_b
        path_loss = self.propagation_imt.get_loss(
            self.parameters,
            self.parameters.imt.frequency,
            imt_ue_station,
            imt_bs_station,
            ant_gain_ue_to_bs,
            ant_gain_bs_to_ue,
        )

        # Collect IMT BS and UE antenna gain samples
        self.path_loss_imt = np.transpose(path_loss)

        # Building entry loss (P.2109) for the UEs flagged as indoor, on
        # every BS <-> UE link (serving and interfering), with the elevation
        # angle of the same (wrapped) geometry used for the beams
        if getattr(self, "imt_indoor_bel", None) is not None:
            elevation = np.abs(self.bs_to_ue_theta - 90.0)
            bel = self.imt_indoor_bel.get_loss(
                float(self.parameters.imt.frequency) * np.ones(elevation.shape),
                elevation, "RANDOM",
                self.parameters.imt.ue.indoor_bel_building_class,
            )
            self.path_loss_imt = self.path_loss_imt + bel * imt_ue_station.indoor[np.newaxis, :]
        self.imt_bs_antenna_gain = ant_gain_bs_to_ue
        self.imt_ue_antenna_gain = np.transpose(ant_gain_ue_to_bs)
        additional_loss = self.parameters.imt.bs.ohmic_loss \
            + self.parameters.imt.ue.ohmic_loss \
            + self.parameters.imt.ue.body_loss

        # calculate coupling loss
        coupling_loss = self.path_loss_imt - self.imt_bs_antenna_gain - \
            self.imt_ue_antenna_gain + additional_loss

        return coupling_loss
    
    def connect_ue_to_bs(self):
        """
        Link the UE's to the serving BS. It is assumed that each group of K*M
        user equipments are distributed and pointed to a certain base station
        according to the decisions taken at TG 5/1 meeting
        """
        num_ue_per_bs = self.parameters.imt.ue.k * self.parameters.imt.ue.k_m
        bs_active = np.where(self.bs.active)[0]
        for bs in bs_active:
            ue_list = [
                i for i in range(
                    bs * num_ue_per_bs, bs * num_ue_per_bs + num_ue_per_bs,
                )
            ]
            self.link[bs] = ue_list
    
    def select_ue(self, random_number_gen: np.random.RandomState):
        """
        Select K UEs randomly from all the UEs linked to one BS as “chosen”
        UEs. These K “chosen” UEs will be scheduled during this snapshot.
        """
        if self.wrap_around_enabled:
            self.bs_to_ue_d_2D, self.bs_to_ue_d_3D, self.bs_to_ue_phi, self.bs_to_ue_theta = \
                self.bs.get_dist_angles_wrap_around(self.ue)
        else:
            self.bs_to_ue_d_2D = self.bs.get_distance_to(self.ue)
            self.bs_to_ue_d_3D = self.bs.get_3d_distance_to(self.ue)
            self.bs_to_ue_phi, self.bs_to_ue_theta = self.bs.get_pointing_vector_to(
                self.ue, )

        bs_active = np.where(self.bs.active)[0]
        for bs in bs_active:
            # select K UE's among the ones that are connected to BS
            random_number_gen.shuffle(self.link[bs])
            K = self.parameters.imt.ue.k
            del self.link[bs][K:]
            # Activate the selected UE's and create beams
            if self.bs.active[bs]:
                self.ue.active[self.link[bs]] = np.ones(K, dtype=bool)
                for ue in self.link[bs]:
                    # add beam to BS antennas

                    # limit beamforming angle (ITU-R WP 5D, Annex 4.2 to
                    # Doc. 5D/413, BS antenna table):
                    # - horizontal coverage range relative to the sector
                    #   azimuth, wrapped so the clip does not break across
                    #   +-180 deg;
                    # - vertical coverage range in the GLOBAL coordinate
                    #   system (90 deg = horizon), which already includes
                    #   the mechanical downtilt (Note 1 of that table).
                    bs_antenna = self.bs.antenna[bs]
                    h_range = self.parameters.imt.bs.antenna.array.horizontal_beamsteering_range
                    v_range = self.parameters.imt.bs.antenna.array.vertical_beamsteering_range
                    rel_phi = wrap2_180(self.bs_to_ue_phi[bs, ue] - self.bs.azimuth[bs])
                    bs_beam_phi = self.bs.azimuth[bs] + np.clip(rel_phi, *h_range)
                    bs_beam_theta = np.clip(self.bs_to_ue_theta[bs, ue], *v_range)

                    bs_antenna.add_beam(
                        bs_beam_phi,
                        bs_beam_theta,
                    )

                    # TODO?: limit beamforming on UE as well
                    # would make sense, but we don't have any parameters
                    # explicitly setting it

                    # add beam to UE antennas
                    self.ue.antenna[ue].add_beam(
                        self.bs_to_ue_phi[bs, ue] - 180,
                        180 - self.bs_to_ue_theta[bs, ue],
                    )
                    # set beam resource block group
                    self.bs_to_ue_beam_rbs[ue] = len(
                        self.bs.antenna[bs].beams_list,
                    ) - 1

    @staticmethod
    def wifi_conducted_power(conducted: float, peak_gain: float, ohmic_loss: float, max_eirp) -> float:
        """
        Conducted power [dBm] of a Wi-Fi node after the optional e.i.r.p.
        limit: e.i.r.p. = conducted + peak antenna gain - ohmic loss. If it
        exceeds max_eirp (dBm over the channel), the conducted power is
        reduced by the excess. max_eirp = None means no limit.
        """
        if max_eirp is None:
            return conducted
        excess = conducted + peak_gain - ohmic_loss - max_eirp
        return conducted - max(excess, 0.0)

    def wifi_half_duplex_enabled(self):
        return getattr(self.parameters.wifi, "prob_DL", None) is not None

    def wifi_cca_power_enabled(self):
        return (self.parameters.general.system == "WIFI"
                and getattr(self.parameters.wifi, "cca_mode", "DISTANCE") == "POWER")

    def wifi_transmitter_indices(self):
        return self.system.ap_tx, self.system.sta_tx

    def wifi_sample_indices(self):
        """Interference samples: receivers in half-duplex; legacy active nodes otherwise."""
        if self.wifi_half_duplex_enabled():
            return self.system.ap_rx, self.system.sta_rx
        return np.flatnonzero(self.system.ap.active), np.flatnonzero(self.system.sta.active)

    def wifi_serving_link_pairs(self):
        if self.wifi_half_duplex_enabled():
            return [(ap, [sta]) for ap, sta, _ in self.system.scheduled_links]
        return [(ap, self.system.link[ap]) for ap in np.flatnonzero(self.system.ap.active)]

    @contextmanager
    def wifi_active_nodes(self, ap_indices, sta_indices):
        """Enable antenna/path-loss evaluation without changing TX/RX membership."""
        ap, sta = self.system.ap, self.system.sta
        ap_active, sta_active = ap.active.copy(), sta.active.copy()
        ap.active[np.asarray(ap_indices, dtype=int)] = True
        sta.active[np.asarray(sta_indices, dtype=int)] = True
        try:
            yield
        finally:
            ap.active[:] = ap_active
            sta.active[:] = sta_active

    def clear_wifi_coupling_cache(self, station=None):
        if station is None:
            self._wifi_coupling_cache = {}
        else:
            cache = getattr(self, "_wifi_coupling_cache", {})
            for key in list(cache):
                if cache[key][0] is station:
                    del cache[key]

    def calculate_coupling_loss_system_imt(self, system_station, imt_station, is_co_channel=True):
        # CCA and SINR must use the same channel realization within a snapshot.
        use_cache = (self.parameters.general.system == "WIFI"
                     and getattr(self.parameters.wifi, "cca_mode", "DISTANCE") == "POWER")
        key = (id(system_station), id(imt_station), bool(is_co_channel))
        cache = getattr(self, "_wifi_coupling_cache", {})
        if use_cache and key in cache:
            _, _, result, metadata = cache[key]
            self.__dict__.update(metadata)
            return result
        result = self._calculate_coupling_loss_system_imt_uncached(
            system_station, imt_station, is_co_channel)
        if use_cache:
            names = (
                "imt_system_path_loss", "system_imt_antenna_gain",
                "imt_system_antenna_gain", "imt_system_antenna_gain_adjacent",
                "imt_ap_path_loss", "imt_sta_path_loss",
                "ap_imt_antenna_gain", "sta_imt_antenna_gain",
                "imt_ap_antenna_gain", "imt_sta_antenna_gain",
                "imt_ap_antenna_gain_adjacent", "imt_sta_antenna_gain_adjacent",
            )
            metadata = {name: getattr(self, name) for name in names if hasattr(self, name)}
            cache[key] = (system_station, imt_station, result, metadata)
            self._wifi_coupling_cache = cache
        return result

    def run_wifi_snapshot(self, random_number_gen, write_to_file, snapshot_number):
        collector = getattr(self, "environment_collector", None)
        if collector is not None:
            collector.begin_snapshot(snapshot_number)
        self.clear_wifi_coupling_cache()
        self.connect_ue_to_bs()
        self.select_ue(random_number_gen)
        self.scheduler()
        uplink = self.parameters.general.imt_link == "UPLINK"
        if uplink:
            self.coupling_loss_imt = self.calculate_intra_imt_coupling_loss(self.ue, self.bs)
            self.power_control()
            self.calculate_sinr()
        else:
            self.power_control()
            if (self.parameters.imt.interfered_with
                    or not self.parameters.imt.imt_dl_intra_sinr_calculation_disabled):
                self.coupling_loss_imt = self.calculate_intra_imt_coupling_loss(self.ue, self.bs)
                self.calculate_sinr()

        self.system.connect_wifi_sta_to_ap(self.parameters.wifi)
        if self.wifi_cca_power_enabled():
            self.run_wifi_cca_power(random_number_gen)
        else:
            self.system.run_csma_ca_scheduling(random_number_gen)
            self.system.point_ap_beams()
            self.power_control_wifi()
            self.calculate_sinr_wifi()

        self.calculate_external_interference_wifi()
        self.calculate_sinr_ext_wifi()
        self.collect_results_wifi(write_to_file, snapshot_number)
        if collector is not None:
            self.finish_environment_snapshot()
            if write_to_file:
                collector.flush(self.results.output_directory)

    def finish_environment_snapshot(self):
        """Register computed receiver totals, including true zero contributions."""
        collector = self.environment_collector
        for station, indices in ((self.system.ap, self.system.ap_rx),
                                 (self.system.sta, self.system.sta_rx)):
            collector.expect(station, indices, 10 ** (.1 * station.rx_interference[indices]), "INTRA")
            collector.expect(station, indices, 10 ** (.1 * station.ext_interference[indices]), "EXTERNAL")
        if self.parameters.general.imt_link == "UPLINK":
            for bs in np.flatnonzero(self.bs.active):
                resources = np.arange(len(self.link[bs]))
                receiver_ids = np.full(len(resources), bs, dtype=int)
                collector.expect(self.bs, receiver_ids, 10 ** (.1 * self.bs.rx_interference[bs]),
                                 "INTRA", resources)
                collector.expect(self.bs, receiver_ids, 10 ** (.1 * self.bs.ext_interference[bs]),
                                 "EXTERNAL", resources)
        else:
            indices = np.flatnonzero(self.ue.active)
            if (self.parameters.imt.interfered_with or
                    not self.parameters.imt.imt_dl_intra_sinr_calculation_disabled):
                collector.expect(self.ue, indices, 10 ** (.1 * self.ue.rx_interference[indices]), "INTRA")
            collector.expect(self.ue, indices, 10 ** (.1 * self.ue.ext_interference[indices]), "EXTERNAL")
        collector.finish_snapshot()

    def calculate_sinr_wifi(self, reuse_coupling_loss=False):
        """Wi-Fi link powers and metrics, always indexed by original node ID."""
        ap, sta = self.system.ap, self.system.sta
        ap_tx, sta_tx = self.system.ap_tx, self.system.sta_tx
        ap_rx, sta_rx = self.system.ap_rx, self.system.sta_rx
        ap_samples, sta_samples = self.wifi_sample_indices()
        needed_ap = np.union1d(ap_tx, np.union1d(ap_rx, ap_samples))
        needed_sta = np.union1d(sta_tx, np.union1d(sta_rx, sta_samples))
        if not reuse_coupling_loss:
            with self.wifi_active_nodes(needed_ap, needed_sta):
                self.coupling_loss_wifi = self.calculate_intra_wifi_coupling_loss(sta, ap)
                self.coupling_loss_ap_ap = self.calculate_intra_wifi_coupling_loss(ap, ap)
                self.coupling_loss_sta_sta = self.calculate_intra_wifi_coupling_loss(sta, sta)

        for node in (ap, sta):
            node.rx_power = np.full(node.num_stations, -500.0)
            for field in ("rx_interference", "intra_interference", "total_interference",
                          "interf_power_total", "snr", "sinr", "sinr_ext"):
                setattr(node, field, np.full(node.num_stations, -np.inf))
            node.has_link = np.zeros(node.num_stations, dtype=bool)

        sta_to_ap = np.full(sta.num_stations, -1, dtype=int)
        for a, stations in self.system.link.items():
            sta_to_ap[np.asarray(stations, dtype=int)] = a
        p_ap = np.array([ap.tx_power[int(i)] for i in ap_tx])
        p_sta = np.array([sta.tx_power[int(i)] for i in sta_tx])
        cl = self.coupling_loss_wifi

        # Every signal is summed in mW; associated useful signals are excluded.
        ap_sta = 10 ** (0.1 * (p_ap[:, None] - cl[ap_tx, :]))
        own_ap_sta = ap_tx[:, None] == sta_to_ap[None, :]
        sta_power = np.sum(ap_sta * ~own_ap_sta, axis=0)
        sta_ap = 10 ** (0.1 * (p_sta[None, :] - cl[:, sta_tx]))
        own_sta_ap = np.arange(ap.num_stations)[:, None] == sta_to_ap[sta_tx][None, :]
        ap_power = np.sum(sta_ap * ~own_sta_ap, axis=1)

        ap_ap = 10 ** (0.1 * (p_ap[:, None] - self.coupling_loss_ap_ap[ap_tx, :]))
        ap_ap[ap_tx[:, None] == np.arange(ap.num_stations)[None, :]] = 0.0
        ap_power += ap_ap.sum(axis=0)
        sta_sta = 10 ** (0.1 * (p_sta[:, None] - self.coupling_loss_sta_sta[sta_tx, :]))
        sta_sta[sta_tx[:, None] == np.arange(sta.num_stations)[None, :]] = 0.0
        sta_power += sta_sta.sum(axis=0)

        if getattr(self, "environment_collector", None) is not None:
            record_environment(self, (sta_ap * ~own_sta_ap)[ap_rx, :], receiver=ap,
                               receiver_ids=ap_rx, transmitter=sta, transmitter_ids=sta_tx,
                               component="INTRA")
            record_environment(self, ap_ap[:, ap_rx], receiver=ap, receiver_ids=ap_rx,
                               transmitter=ap, transmitter_ids=ap_tx, component="INTRA", axis=0)
            record_environment(self, (ap_sta * ~own_ap_sta)[:, sta_rx], receiver=sta,
                               receiver_ids=sta_rx, transmitter=ap, transmitter_ids=ap_tx,
                               component="INTRA", axis=0)
            record_environment(self, sta_sta[:, sta_rx], receiver=sta, receiver_ids=sta_rx,
                               transmitter=sta, transmitter_ids=sta_tx, component="INTRA", axis=0)

        with np.errstate(divide="ignore"):
            ap.rx_power[ap_rx] = 10 * np.log10(np.sum(sta_ap * own_sta_ap, axis=1)[ap_rx])
            if len(ap_tx):
                served = own_ap_sta[:, sta_rx].any(axis=0)
                receivers = sta_rx[served]
                rows = np.argmax(own_ap_sta[:, receivers], axis=0)
                sta.rx_power[receivers] = p_ap[rows] - cl[ap_tx[rows], receivers]
            ap.rx_interference[ap_rx] = 10 * np.log10(ap_power[ap_rx])
            sta.rx_interference[sta_rx] = 10 * np.log10(sta_power[sta_rx])
            ap.intra_interference[ap_samples] = 10 * np.log10(ap_power[ap_samples])
            sta.intra_interference[sta_samples] = 10 * np.log10(sta_power[sta_samples])

        self.calculate_thermal_noise_wifi()
        for node, receivers in ((ap, ap_rx), (sta, sta_rx)):
            node.has_link[receivers] = True
            node.total_interference[receivers] = 10 * np.log10(
                10 ** (0.1 * node.rx_interference[receivers])
                + 10 ** (0.1 * node.thermal_noise[receivers]))
            node.snr[receivers] = node.rx_power[receivers] - node.thermal_noise[receivers]
            node.sinr[receivers] = node.rx_power[receivers] - node.total_interference[receivers]
        self.ap_rx_active, self.sta_rx_active = ap_rx.copy(), sta_rx.copy()
        self.system.sinr = np.concatenate((ap.sinr[ap_rx], sta.sinr[sta_rx]))
        self.system.snr = np.concatenate((ap.snr[ap_rx], sta.snr[sta_rx]))

    def imt_power_at_wifi_nodes(self):
        ap = np.flatnonzero(self.system.ap.active)
        sta = np.flatnonzero(self.system.sta.active)
        linear_ap, linear_sta = self.imt_to_wifi_linear(ap, sta)
        with np.errstate(divide="ignore"):
            return 10 * np.log10(linear_ap), 10 * np.log10(linear_sta)

    def run_wifi_cca_power(self, random_number_gen):
        wifi, system = self.parameters.wifi, self.system
        ap, sta = system.ap, system.sta
        links = system.draw_csma_links(random_number_gen)
        system.set_links_state(links)
        system.point_ap_beams()
        self.power_control_wifi()
        self.coupling_loss_wifi = self.calculate_intra_wifi_coupling_loss(sta, ap)
        self.coupling_loss_ap_ap = self.calculate_intra_wifi_coupling_loss(ap, ap)
        self.coupling_loss_sta_sta = self.calculate_intra_wifi_coupling_loss(sta, sta)
        n = len(links)
        if wifi.cca_detect_imt and n:
            collector = getattr(self, "environment_collector", None)
            if collector is None:
                imt_ap, imt_sta = self.imt_power_at_wifi_nodes()
            else:
                # Sensing precedes the final schedule and is not receiver data.
                with collector.suspended():
                    imt_ap, imt_sta = self.imt_power_at_wifi_nodes()
        else:
            imt_ap = np.full(ap.num_stations, -np.inf)
            imt_sta = np.full(sta.num_stations, -np.inf)
        is_ap = np.array([link[2] for link in links], dtype=bool)
        idx = np.array([a if dl else s for a, s, dl in links], dtype=int)
        power = np.array([ap.tx_power[i] if dl else sta.tx_power[i]
                          for dl, i in zip(is_ap, idx)], dtype=float)
        # Index each station type separately; np.where would evaluate both arrays.
        imt = np.empty(n)
        imt[is_ap] = imt_ap[idx[is_ap]]
        imt[~is_ap] = imt_sta[idx[~is_ap]]
        a, s = np.flatnonzero(is_ap), np.flatnonzero(~is_ap)
        coupling = np.empty((n, n))
        coupling[np.ix_(a, a)] = self.coupling_loss_ap_ap[np.ix_(idx[a], idx[a])]
        coupling[np.ix_(a, s)] = self.coupling_loss_wifi[np.ix_(idx[a], idx[s])]
        coupling[np.ix_(s, a)] = self.coupling_loss_wifi[np.ix_(idx[a], idx[s])].T
        coupling[np.ix_(s, s)] = self.coupling_loss_sta_sta[np.ix_(idx[s], idx[s])]
        transmits, blocked_imt = system.cca_power_contention(
            power[:, None] - coupling, imt, float(wifi.bandwidth),
            wifi.cca_pd_threshold, wifi.cca_ed_threshold)
        winners = [link for link, won in zip(links, transmits) if won]
        system.set_links_state(winners)
        system.cca_links_intent = n
        system.cca_links_tx = len(winners)
        system.cca_links_blocked_imt = int(np.sum(blocked_imt))
        for field, value in (("system_cca_links_intent", n),
                             ("system_cca_links_tx", len(winners)),
                             ("system_cca_links_blocked_imt", int(np.sum(blocked_imt)))):
            getattr(self.results, field).append(value)
        system.point_ap_beams()
        self.power_control_wifi()
        self.calculate_sinr_wifi(reuse_coupling_loss=True)

    def calculate_external_interference_wifi(self):
        ap_samples, sta_samples = self.wifi_sample_indices()
        ap_needed = np.union1d(ap_samples, self.system.ap_rx)
        sta_needed = np.union1d(sta_samples, self.system.sta_rx)
        linear_ap, linear_sta = self.imt_to_wifi_linear(ap_needed, sta_needed)
        self.calculate_thermal_noise_wifi()
        for node, needed, samples, receivers, linear in (
            (self.system.ap, ap_needed, ap_samples, self.system.ap_rx, linear_ap),
            (self.system.sta, sta_needed, sta_samples, self.system.sta_rx, linear_sta),
        ):
            node.ext_interference = np.full(node.num_stations, -np.inf)
            with np.errstate(divide="ignore"):
                node.ext_interference[needed] = 10 * np.log10(linear[needed])
            node.inr = node.ext_interference - node.thermal_noise
            # Total interference excludes receiver noise.
            node.interf_power_total[samples] = 10 * np.log10(
                10 ** (0.1 * node.intra_interference[samples]) + linear[samples])
            node.sinr_ext[receivers] = node.rx_power[receivers] - 10 * np.log10(
                10 ** (0.1 * node.total_interference[receivers]) + linear[receivers])
        self.system.inr = np.concatenate((
            self.system.ap.inr[ap_samples], self.system.sta.inr[sta_samples]))
        self.system.ext_interference = np.concatenate((
            self.system.ap.ext_interference[ap_samples],
            self.system.sta.ext_interference[sta_samples]))
        self.system.sinr_ext = np.concatenate((
            self.system.ap.sinr_ext[self.system.ap_rx],
            self.system.sta.sinr_ext[self.system.sta_rx]))



    def calculate_thermal_noise_wifi(self):
        """Calculate Wi-Fi receiver noise [dBm], including each node's noise figure."""
        noise_no_nf = (
            10 * np.log10(BOLTZMANN_CONSTANT * self.param_system.noise_temperature * 1e3)
            + 10 * np.log10(self.param_system.bandwidth * 1e6)
        )
        self.system.thermal_noise = noise_no_nf
        self.system.ap.thermal_noise = noise_no_nf + self.system.ap.noise_figure
        self.system.sta.thermal_noise = noise_no_nf + self.system.sta.noise_figure

    def calculate_intra_wifi_coupling_loss(self,
            wifi_sta_station: StationManager,
            wifi_ap_station: StationManager
        
    ) -> np.array:
        """
        Calculates the coupling loss (path loss + antenna gains + other losses) between
        Wi-Fi stations (STA and AP).

        Returns an numpy array with wifi_ap_station.size X wifi_sta_station.size with coupling loss
        values.

        Parameters
        ----------
        system_station : StationManager
            A StationManager object representing Wi-Fi STA stations
        wifi_station : StationManager
            A StationManager object representing Wi-Fi AP stations
        is_co_channel : bool, optional
            Whether the interference analysis is co-channel or not, by default True.
            This parameter is ignored. It's kept to maintain method interface.

        Returns
        -------
        np.array
            Returns an numpy array with wifi_ap_station.size X wifi_sta_station.size with coupling loss
            values.
        """
        # Calculate the antenna gains

        ant_gain_ap_to_sta = self.calculate_gains(
            wifi_ap_station, wifi_sta_station
        )
        ant_gain_sta_to_ap = self.calculate_gains(
            wifi_sta_station, wifi_ap_station
        )

        # Calculate the path loss between Wi-Fi stations. Primarily used for UL power control.

        # Note on the array dimensions for coupling loss calculations:
        # The function get_loss returns an array station_a x station_b
        path_loss = self.propagation_system.get_loss(
            self.parameters,
            self.parameters.wifi.frequency,
            wifi_sta_station,
            wifi_ap_station,
            ant_gain_sta_to_ap,
            ant_gain_ap_to_sta,
        )

        if wifi_sta_station is wifi_ap_station:
            np.fill_diagonal(path_loss, np.inf)
            if wifi_sta_station.station_type is StationType.WIFI_STA and wifi_ap_station.station_type is StationType.WIFI_STA:
                self.path_loss_sta_sta = np.transpose(path_loss)
            else:
                self.path_loss_ap_ap = np.transpose(path_loss)

        else:
            # Collect Wi-Fi AP and STA antenna gain samples
            self.path_loss_wifi = np.transpose(path_loss)
            self.ap_antenna_gain = ant_gain_ap_to_sta
            self.sta_antenna_gain = np.transpose(ant_gain_sta_to_ap)
    
        additional_loss = self.parameters.wifi.ap.ohmic_loss \
            + self.parameters.wifi.sta.ohmic_loss \
            + self.parameters.wifi.sta.body_loss

        # calculate coupling loss
        coupling_loss = (
            np.transpose(path_loss) - ant_gain_ap_to_sta - np.transpose(ant_gain_sta_to_ap)
        ) + additional_loss

        return coupling_loss
    
    def scheduler(self):
        """
        This scheduler divides the available resource blocks among UE's for
        a given BS
        """
        '''if self.parameters.general.system == "WIFI":
            ap_active = np.where(self.system.ap.active)[0]
            for ap in ap_active:
                sta = self.system.link[ap]
                self.system.ap.bandwidth[ap] = self.system.num_rb_per_sta * \
                    self.parameters.wifi.rb_bandwidth
                self.system.sta.bandwidth[sta] = self.system.num_rb_per_sta * \
                    self.parameters.wifi.rb_bandwidth'''
                
        bs_active = np.where(self.bs.active)[0]
        self.bs.center_freq = np.zeros(
            (self.bs.num_stations, self.parameters.imt.ue.k)
        )
        for bs in bs_active:
            ue = self.link[bs]
            # NOTE: since all calculations are done per beam, we consider tx bw
            # instead of channel bw
            num_rb_per_beam = self.num_rb_per_ue
            self.bs.bandwidth[bs] = num_rb_per_beam * \
                self.parameters.imt.rb_bandwidth
            self.ue.bandwidth[ue] = self.num_rb_per_ue * \
                self.parameters.imt.rb_bandwidth
            self.ue.center_freq[ue] = np.array([
                self.parameters.imt.frequency +
                self.num_rb_per_ue * self.parameters.imt.rb_bandwidth * (i - (len(ue) - 1) / 2) for i in range(len(ue))
            ])
            # NOTE: bs beam has same tx bw as its assigned UEs
            self.bs.center_freq[bs] = self.ue.center_freq[ue]

    def calculate_gains(
        self,
        station_1: StationManager,
        station_2: StationManager,
        c_channel=True,
    ) -> np.array:
        """
        Calculates the gains of antennas in station_1 in the direction of
        station_2
        """

        station_1_active = np.where(station_1.active)[0]
        station_2_active = np.where(station_2.active)[0]

        # Initialize variables (phi, theta, beams_idx)
        if station_1.station_type is StationType.IMT_BS:
            if station_2.station_type is StationType.IMT_UE:
                phi = self.bs_to_ue_phi
                theta = self.bs_to_ue_theta
                beams_idx = self.bs_to_ue_beam_rbs[station_2_active]
                
            else:
                phi, theta = station_1.get_pointing_vector_to(station_2)
                phi = np.repeat(phi, self.parameters.imt.ue.k, 0)
                theta = np.repeat(theta, self.parameters.imt.ue.k, 0)
                beams_idx = np.tile(
                    np.arange(self.parameters.imt.ue.k), self.bs.num_stations,
                )

        
        elif station_1.station_type is StationType.IMT_UE and \
                station_2.station_type is StationType.IMT_BS and self.wrap_around_enabled:
            # Same geometry as the path loss and the BS beams (wrap-around):
            # the UE -> BS direction is the reverse of the wrapped BS -> UE one
            phi = wrap2_180(np.transpose(self.bs_to_ue_phi) + 180)
            theta = 180 - np.transpose(self.bs_to_ue_theta)
            beams_idx = np.zeros(len(station_2_active), dtype=int)

        elif np.isin(station_1.station_type, [StationType.IMT_UE, StationType.WIFI_STA]).any():
            phi, theta = station_1.get_pointing_vector_to(station_2)
            beams_idx = np.zeros(len(station_2_active), dtype=int)

        elif not station_1.is_imt_station and not station_1.is_wifi_station():
            phi, theta = station_1.get_pointing_vector_to(station_2)
            beams_idx = np.zeros(len(station_2_active), dtype=int)    

        elif station_1.station_type is StationType.WIFI_APS:
            # The ap_to_*_phi/theta matrices allocated in initialize_wifi are
            # never filled; use the actual geometry (as for STAs) so that a
            # directional or beamforming AP antenna gets correct angles.
            phi, theta = station_1.get_pointing_vector_to(station_2)
            beams_idx = np.zeros(len(station_2_active), dtype=int)

        else:
            phi, theta = station_1.get_pointing_vector_to(station_2)
            beams_idx = np.zeros(len(station_2_active), dtype=int)
                
        

        # Calculate gains
        gains = np.zeros(phi.shape)
        if station_1.station_type is StationType.IMT_BS and not station_2.is_imt_station():
            off_axis_angle = station_1.get_off_axis_angle(station_2)
            for k in station_1_active:
                for b in range(
                    k * self.parameters.imt.ue.k,
                        (k + 1) * self.parameters.imt.ue.k):
                    gains[b,
                          station_2_active] = station_1.antenna[k].calculate_gain(phi_vec=phi[b,
                                                                                              station_2_active],
                                                                                  theta_vec=theta[b,
                                                                                                  station_2_active,
                                                                                                  ],
                                                                                  beams_l=np.repeat(beams_idx[b],
                                                                                                    len(station_2_active)),
                                                                                  co_channel=c_channel,
                                                                                  off_axis_angle_vec=off_axis_angle[k,
                                                                                                                    station_2_active])

        elif station_1.station_type is StationType.IMT_UE and not station_2.is_imt_station():
            off_axis_angle = station_1.get_off_axis_angle(station_2)
            for k in station_1_active:
                gains[k, station_2_active] = station_1.antenna[k].calculate_gain(
                    off_axis_angle_vec=off_axis_angle[k, station_2_active],
                    phi_vec=phi[k, station_2_active],
                    theta_vec=theta[
                        k,
                        station_2_active,
                    ],
                    beams_l=beams_idx,
                    co_channel=c_channel,
                )

        elif station_1.is_wifi_station():
            off_axis_angle = station_1.get_off_axis_angle(station_2)
            for k in station_1_active:
                kw = dict(
                    off_axis_angle_vec=off_axis_angle[k, station_2_active],
                    phi_vec=phi[k, station_2_active],
                    theta_vec=theta[k, station_2_active],
                )
                if isinstance(station_1.antenna[k], AntennaBeamformingWifi):
                    # AP with beamforming: gain of its single beam (pointed
                    # at its STA), not the best beam for each direction
                    kw["beams_l"] = np.zeros(len(station_2_active), dtype=int)
                    kw["co_channel"] = c_channel
                gains[k, station_2_active] = station_1.antenna[k].calculate_gain(**kw)

        elif station_1.station_type is StationType.RNS:
            gains[0, station_2_active] = station_1.antenna[0].calculate_gain(
                phi_vec=phi[0, station_2_active],
                theta_vec=theta[0, station_2_active],
            )

        elif not station_1.is_imt_station() and not station_1.is_wifi_station():
            off_axis_angle = station_1.get_off_axis_angle(station_2)
            phi, theta = station_1.get_pointing_vector_to(station_2)
            for k in station_1_active:
                gains[k, station_2_active] = \
                    station_1.antenna[k].calculate_gain(
                        off_axis_angle_vec=off_axis_angle[k, station_2_active],
                        theta_vec=theta[k, station_2_active],
                        phi_vec=phi[k, station_2_active],
                )
        else:  # for IMT <-> IMT
            off_axis_angle = station_1.get_off_axis_angle(station_2)
            for k in station_1_active:
                gains[k, station_2_active] = station_1.antenna[k].calculate_gain(
                    off_axis_angle_vec=off_axis_angle[k, station_2_active],
                    phi_vec=phi[k, station_2_active],
                    theta_vec=theta[
                        k,
                        station_2_active,
                    ],
                    beams_l=beams_idx,
                )
        return gains

    def calculate_imt_tput(
        self,
        sinr: np.array,
        sinr_min: float,
        sinr_max: float,
        attenuation_factor: float,
    ) -> np.array:
        """
        Calculate IMT throughput based on SINR and attenuation factor.

        Args:
            sinr (np.array): Array of SINR values.
            sinr_min (float): Minimum SINR threshold.
            sinr_max (float): Maximum SINR threshold.
            attenuation_factor (float): Attenuation factor for throughput calculation.

        Returns:
            np.array: Array of throughput values.
        """
        tput_min = 0
        tput_max = attenuation_factor * \
            math.log2(1 + math.pow(10, 0.1 * sinr_max))

        tput = attenuation_factor * np.log2(1 + np.power(10, 0.1 * sinr))

        id_min = np.where(sinr < sinr_min)[0]
        id_max = np.where(sinr > sinr_max)[0]

        if len(id_min) > 0:
            tput[id_min] = tput_min
        if len(id_max) > 0:
            tput[id_max] = tput_max

        return tput

    def calculate_wifi_tput(
        self,
        sinr: np.array,
    ) -> np.array:
        """
        Calculate Wi-Fi 6 throughput based on SINR and MCS.

        This model considers Wi-Fi 6 (IEEE 802.11ax) operating with:

            - Channel bandwidth: 80 MHz
            - Number of spatial streams: 1
            - Guard Interval (GI): 0.8 us

        The throughput values correspond to the theoretical PHY rates
        for an 80 MHz channel and 1 spatial stream.

        The SINR thresholds used to select each MCS are approximate
        values for simulation purposes. They are not normative SINR
        thresholds defined by IEEE 802.11ax.

        Args:
            sinr (np.array):
                Array containing SINR values in dB.

        Returns:
            np.array:
                Array containing the corresponding Wi-Fi throughput
                values in Mbps.

        MCS:
            MCS 0  -> 36.0 Mbps
            MCS 1  -> 72.1 Mbps
            MCS 2  -> 108.1 Mbps
            MCS 3  -> 144.1 Mbps
            MCS 4  -> 216.2 Mbps
            MCS 5  -> 288.2 Mbps
            MCS 6  -> 324.3 Mbps
            MCS 7  -> 360.3 Mbps
            MCS 8  -> 432.4 Mbps
            MCS 9  -> 480.4 Mbps
            MCS 10 -> 540.4 Mbps
            MCS 11 -> 600.5 Mbps

        Note:
            The throughput values above are specifically for an
            80 MHz Wi-Fi 6 channel with one spatial stream and
            0.8 us guard interval.
        """

        mcs_sinr_thresholds = np.array([
            2,   # MCS 0
            5,   # MCS 1
            8,   # MCS 2
            11,  # MCS 3
            14,  # MCS 4
            17,  # MCS 5
            19,  # MCS 6
            21,  # MCS 7
            24,  # MCS 8
            27,  # MCS 9
            30,  # MCS 10
        ])

        mcs_throughput = np.array([
            36.0,   # MCS 0  - 80 MHz
            72.1,   # MCS 1  - 80 MHz
            108.1,  # MCS 2  - 80 MHz
            144.1,  # MCS 3  - 80 MHz
            216.2,  # MCS 4  - 80 MHz
            288.2,  # MCS 5  - 80 MHz
            324.3,  # MCS 6  - 80 MHz
            360.3,  # MCS 7  - 80 MHz
            432.4,  # MCS 8  - 80 MHz
            480.4,  # MCS 9  - 80 MHz
            540.4,  # MCS 10 - 80 MHz
            600.5,  # MCS 11 - 80 MHz
        ])

        tput = np.zeros_like(sinr, dtype=float)

        
        for mcs, threshold in enumerate(mcs_sinr_thresholds):
            if mcs == len(mcs_sinr_thresholds) - 1:
                mask = sinr >= threshold
            else:
                next_threshold = mcs_sinr_thresholds[mcs + 1]
                mask = (sinr >= threshold) & (sinr < next_threshold)

            tput[mask] = mcs_throughput[mcs]

        tput[sinr < mcs_sinr_thresholds[0]] = 0.0

        return tput

    def calculate_bw_weights(
            self,
            bw_ue: np.array,
            fc_ue: np.array,
            bw_sys: float,
            fc_sys: float) -> np.array:
        """
        Calculates the weight that each resource block group of IMT base stations
        will have when estimating the interference to other systems based on
        the bandwidths of both systems.

        Parameters
        ----------
            bw_imt : bandwidth of IMT system
            bw_sys : bandwidth of other system
            ue_k : number of UE's allocated to each IMT base station; it also
                corresponds to the number of resource block groups

        Returns
        -------
            K-dimentional array of weights
        """
        ue_min_f = fc_ue - bw_ue / 2
        ue_max_f = fc_ue + bw_ue / 2

        sys_min_f = fc_sys - bw_sys / 2
        sys_max_f = fc_sys + bw_sys / 2

        # NOTE: using clip is necessary to prevent
        # floating point error to impact the expected result range [0, 1]
        overlap = np.clip((
            np.minimum(ue_max_f, sys_max_f) - np.maximum(ue_min_f, sys_min_f)
        ) / bw_ue, 0.0, 1.0)

        return overlap

    def plot_scenario(self):
        """
        Plot the current simulation scenario, including network topology and user equipments.
        """
        fig = plt.figure(figsize=(8, 8), facecolor='w', edgecolor='k')
        ax = fig.gca()

        # Plot network topology
        self.topology.plot(ax)

        # Plot user equipments
        ax.scatter(
            self.ue.x, self.ue.y, color='r',
            edgecolor="w", linewidth=0.5, label="UE",
        )

#        wedge = Wedge((0, 0), 300, 0, 360, 290, color='b', alpha=0.2, fill=True)
#        ax.add_artist(wedge)

        # Plot UE's azimuth
        d = 0.1 * self.topology.cell_radius
        for i in range(len(self.ue.x)):
            plt.plot(
                [self.ue.x[i], self.ue.x[i] + d *
                    math.cos(math.radians(self.ue.azimuth[i]))],
                [
                    self.ue.y[i], self.ue.y[i] + d *
                    math.sin(math.radians(self.ue.azimuth[i])),
                ],
                'r-',
            )

        plt.axis('image')
        plt.title("Simulation scenario")
        plt.xlabel("x-coordinate [m]")
        plt.ylabel("y-coordinate [m]")
        plt.legend(loc="upper left", scatterpoints=1)
        plt.tight_layout()
        plt.show()

        if self.parameters.imt.topology == "INDOOR":
            fig = plt.figure(figsize=(8, 8), facecolor='w', edgecolor='k')
            ax = fig.gca()

            # Plot network topology
            self.topology.plot(ax, top_view=False)

            # Plot user equipments
            ax.scatter(
                self.ue.x, self.ue.height, color='r',
                edgecolor="w", linewidth=0.5, label="UE",
            )

            plt.title("Simulation scenario: side view")
            plt.xlabel("x-coordinate [m]")
            plt.ylabel("z-coordinate [m]")
            plt.legend(loc="upper left", scatterpoints=1)
            plt.tight_layout()
            plt.show()

#        sys.exit(0)

    @abstractmethod
    def snapshot(self, *args, **kwargs):
        """
        Performs a single snapshot.
        """

    @abstractmethod
    def power_control(self):
        """
        Apply downlink power control algorithm
        """

    @abstractmethod
    def collect_results(self, *args, **kwargs):
        """
        Collects results.
        """
