
# -*- coding: utf-8 -*-
"""Implements ITU-R P.452 clear-air propagation model and related calculations."""
import numpy as np
from multipledispatch import dispatch

from sharc.propagation.propagation import Propagation
from sharc.propagation.propagation_path import PropagationPath
from sharc.parameters.parameters import Parameters
from sharc.parameters.parameters_p452 import ParametersP452
from sharc.propagation.clear_air_452_aux import p676_ga
from sharc.propagation.clear_air_452_aux import inv_cum_norm
from sharc.support.enumerations import StationType
from sharc.propagation.propagation_clutter_loss import PropagationClutterLoss
from sharc.propagation.propagation_building_entry_loss import PropagationBuildingEntryLoss


class PropagationClearAir(Propagation):
    """Basic transmission loss due to free-space propagation and attenuation by atmospheric gases."""

    def __init__(
            self,
            random_number_gen: np.random.RandomState,
            model_params: ParametersP452):
        """Initialize PropagationClearAir with a random number generator and model parameters."""
        super().__init__(random_number_gen)
        self.needs_antenna_gains = True

        self.clutter = PropagationClutterLoss(random_number_gen)
        self.building_entry = PropagationBuildingEntryLoss(
            self.random_number_gen,
        )
        self.building_loss = 20
        self.model_params = model_params

    @staticmethod
    def closs_corr(f, d, h, zone, htg, hrg, ha_t, ha_r, dk_t, dk_r):
        """Apply clutter loss correction according to ITU-R P.452-16."""
        index1 = 1
        index2 = d.size

        htgc = htg
        hrgc = hrg

        Aht = 0
        Ahr = 0

        ha = ha_t
        dk = dk_t

        if ha > htg:
            Ffc = 0.25 + 0.375 * (1 + np.tanh(7.5 * (f - 0.5)))  # (57a)
            Aht = 10.25 * Ffc * \
                np.exp(-dk) * (1 - np.tanh(6 * (htg / ha - 0.625))) - \
                0.33  # (57)

            kk = np.nonzero(d >= dk)

            if kk.size:
                index1 = kk[0]
            else:
                index1 = d.size

            htgc = ha_t

        ha = ha_r
        dk = dk_r

        if ha > hrg:
            Ffc = 0.25 + 0.375 * (1 + np.tanh(7.5 * (f - 0.5)))  # (57a)
            Ahr = 10.25 * Ffc * \
                np.exp(-dk) * (1 - np.tanh(6 * (hrg / ha - 0.625))) - \
                0.33  # (57)

            kk = np.nonzero(d <= d[-1] - dk)
            if kk.size:
                index2 = kk[-1]
            else:
                index2 = 1

            hrgc = ha_r

        # Modify the path

        if (index2 - index1 <
                3):  # at least two points between the clutter at Tx and Rx sides
            error_message = "tl_p452: closs_corr: the sum of clutter nominal distances is larger than the path length."
            raise ValueError(error_message)

        dc = d[index1 - 1:index2] - d[index1 - 1]
        hc = h[index1 - 1:index2]
        zonec = zone[index1 - 1:index2]

        return dc, hc, zonec, htgc, hrgc, Aht, Ahr

    @staticmethod
    def longest_cont_dist(d, zone, zone_r):
        """Return the longest continuous distance in a given zone."""
        dm = 0

        if zone_r == 12:
            aux = (zone == 1) + (zone == 2)
        else:
            aux = zone == zone_r

        aux = np.append(0, np.append(aux, 0))
        aux = np.diff(aux)
        start = np.where(aux == 1)[0]
        stop = np.where(aux == -1)[0] - 1

        start = np.atleast_1d(start)
        stop = np.atleast_1d(stop)
        n = start.size

        for i in range(n):
            delta = 0
            if (d[stop[i]] < d[-1]):
                delta = delta + (d[stop[i] + 1] - d[stop[i]]) / 2.0

            if (d[start[i]] > 0):
                delta = delta + (d[stop[i]] - d[stop[i] - 1]) / 2.0

            dm = max(d[stop[i]] - d[start[i]] + delta, dm)

        return dm

    @staticmethod
    def beta0(phi, dtm, dlm):
        """Calculate the time percentage beta0 for anomalous propagation as per ITU-R P.452.

        Parameters
        ----------
        phi : float
            Latitude.
        dtm : float
            Longest continuous land path.
        dlm : float
            Longest continuous sea path.

        Returns
        -------
        float
            Time percentage beta0.
        """
        """Calculate the time percentage beta0 for anomalous propagation."""
        tau = 1 - np.exp(-(4.12 * 1e-4 * dlm ** 2.41))  # (3a)

        mu1 = (
            10 ** (-dtm / (16 - 6.6 * tau)) + 10 **
            (-5 * (0.496 + 0.354 * tau))
        ) ** 0.2

        indices = np.nonzero(mu1 > 1)
        mu1[indices] = 1

        if abs(phi) <= 70:
            mu4 = 10 ** ((-0.935 + 0.0176 * abs(phi)) * np.log10(mu1))
            b0 = 10 ** (-0.015 * abs(phi) + 1.67) * mu1 * mu4
        else:
            mu4 = 10 ^ (0.3 * np.log10(mu1))
            b0 = 4.17 * mu1 * mu4

        return b0

    @staticmethod
    def earth_rad_eff(DN):
        """Calculate the effective Earth radii (ae, ab) for the given refractivity lapse-rate DN."""
        k50 = 157 / (157 - DN)
        ae = 6371 * k50

        kbeta = 3

        ab = 6371 * kbeta

        return ae, ab

    @staticmethod
    def smooth_earth_heights(d, h, htg, hrg, ae, f):
        """Compute smooth Earth heights and related parameters for the path profile as per ITU-R P.452.

        Parameters
        ----------
        d : np.ndarray
            Distance array along the path.
        h : np.ndarray
            Height array along the path.
        htg : float
            Transmitter ground height.
        hrg : float
            Receiver ground height.
        ae : float
            Effective Earth radius.
        f : float
            Frequency in GHz.

        Returns
        -------
        tuple
            Smoothed heights and related parameters for the diffraction model.
        """
        """Compute smooth Earth heights and related parameters for the path profile as per ITU-R P.452.

        Parameters
        ----------
        d : np.ndarray
            Distance array along the path.
        h : np.ndarray
            Height array along the path.
        htg : float
            Transmitter ground height.
        hrg : float
            Receiver ground height.
        ae : float
            Effective Earth radius.
        f : float
            Frequency in GHz.

        Returns
        -------
        tuple
            Smoothed heights and related parameters for the diffraction model.
        """
        """Calculate smooth Earth heights for the path profile."""
        n = d.size
        dtot = d[-1]

        # Tx and Rx antenna heights above mean sea level amsl(m)
        hts = h[0] + htg
        hrs = h[-1] + hrg

        # Section 5.1.6.2
        v1 = 0
        for ii in range(1, n):
            v1 = v1 + (d[ii] - d[ii - 1]) * (h[ii] + h[ii - 1])  # Eq(161)

        v2 = 0
        for ii in range(2, n):
            v2 = v2 + (d[ii] - d[ii - 1]) * (
                h[ii] * (
                    2 * d[ii] + d[ii - 1]
                    # Eq(162)
                ) + h[ii - 1] * (d[ii] + 2 * d[ii - 1])
            )

        hst = (2 * v1 * dtot - v2) / dtot ** 2  # Eq(163)
        hsr = (v2 - v1 * dtot) / dtot ** 2  # Eq(164)

        # Section 5.1.6.3
        HH = h - (hts * (dtot - d) + hrs * d) / dtot  # Eq(165d)
        hobs = max(HH[1:n - 1])  # Eq(165a)

        alpha_obt = max(HH[1:n - 1] / d[1:n - 1])  # Eq(165b)
        alpha_obr = max(HH[1:n - 1] / (dtot - d[1:n - 1]))  # Eq(165c)

        # Calculate provisional values for the Tx and Rx smooth surface heights
        denom_ab = alpha_obt + alpha_obr
        if denom_ab > 0:
            gt = alpha_obt / denom_ab  # Eq(166e)
            gr = alpha_obr / denom_ab  # Eq(166f)
        else:
            gt = 0.0
            gr = 0.0

        if hobs <= 0:
            hstp = hst
            hsrp = hsr
        else:
            hstp = hst - hobs * gt
            hsrp = hsr - hobs * gr

        # calculate the final values as required by the diffraction model
        if hstp >= h[0]:
            hstd = h[0]
        else:
            hstd = hstp

        if hsrp > h[-1]:
            hsrd = h[-1]
        else:
            hsrd = hsrp

        # Interfering antenna horizon elevation angle and distance
        ii = np.arange(1, n - 1)

        theta = 1000 * np.arctan((h[ii] - hts) /
                                 (1000 * d[ii]) - d[ii] / (2 * ae))

        # theta(theta < 0) = 0; % condition below equation(152)

        theta_t = max(theta)

        theta_td = 1000 * np.arctan((hrs - hts) /
                                    (1000 * dtot) - dtot / (2 * ae))
        theta_rd = 1000 * np.arctan((hts - hrs) /
                                    (1000 * dtot) - dtot / (2 * ae))

        if theta_t > theta_td:
            pathtype = 2  # transhorizon
        else:
            pathtype = 1  # los

        kindex = np.nonzero(theta == theta_t)

        lt = kindex[0] + 1

        dlt = d[lt]

        # Interfered-with antenna horizon elevation angle and distance

        theta = 1000 * \
            np.arctan((h[ii] - hrs) / (1000 * (dtot - d[ii])) -
                      (dtot - d[ii]) / (2 * ae))

        # theta(theta < 0) = 0;

        theta_r = max(theta)

        kindex = np.nonzero(np.ravel(theta) == theta_r)
        lr = kindex[-1] + 1

        dlr = dtot - d[lr]

        if pathtype == 1:
            theta_t = theta_td
            theta_r = theta_rd

            ii = np.arange(1, n - 1)

            lamb = 0.3 / f
            Ce = 1 / ae

            nu = (h[ii] + 500 * Ce * d[ii] * (dtot - d[ii]) - (hts * (dtot - d[ii]) +
                  hrs * d[ii]) / dtot) * np.sqrt(0.002 * dtot / (lamb * d[ii] * (dtot - d[ii])))
            numax = max(nu)

            kindex = np.nonzero(nu == numax)
            lt = kindex[-1] + 1
            dlt = d[lt]
            dlr = dtot - dlt
            kindex = np.nonzero(dlr <= dtot - d[ii])
            lr = kindex[0][-1] + 1

        # Angular distance

        theta_tot = 1e3 * dtot / ae + theta_t + theta_r

        # Section 5.1.6.4 Ducting / layer-reflection model

        # Calculate the smooth-Earth heights at transmitter and receiver as
        # required for the roughness factor

        hst = min(hst, h[0])
        hsr = min(hsr, h[-1])

        # Slope of the smooth - Earth surface
        m = (hsr - hst) / dtot

        # The terminal effective heigts for the ducting / layer - reflection
        # model
        hte = htg + h[0] - hst
        hre = hrg + h[-1] - hsr

        ii = np.arange(lt, lr + 1)
        hm = max(h[ii] - (hst + m * d[ii]))

        return hst, hsr, hstd, hsrd, hte, hre, hm, dlt, dlr, theta_t, theta_r, theta_tot, pathtype

    @staticmethod
    def path_fraction(d, zone, zone_r):
        """Calculate the fraction of the path in a given zone as per ITU-R P.452.

        Parameters
        ----------
        d : np.ndarray
            Distance array along the path.
        zone : np.ndarray
            Zone type array.
        zone_r : int
            Zone type to search for.

        Returns
        -------
        float
            Fraction of the path in the specified zone.
        """
        """Calculate the fraction of the path in a given zone."""
        dm = 0

        aux = np.nonzero(zone == zone_r)
        start = aux[0]  # actually find_intervals
        stop = aux[-1]
        start = np.atleast_1d(start)
        stop = np.atleast_1d(stop)

        n = start.size

        for i in range(n):
            delta = 0
            if (d(stop[1]) < d[-1]):
                delta = delta + (d(stop[i] + 1) - d(stop[i])) / 2.0

            if (d(start[i]) > 0):
                delta = delta + (d(stop[i]) - d(stop[i] - 1)) / 2.0

            dm = dm + d(stop[i]) - d(start[i]) + delta

        omega = dm / (d[-1] - d[0])

        return omega

    @staticmethod
    def pl_los(d, f, p, b0, w, T, press, dlt, dlr):
        """Calculate the basic transmission loss not exceeded for time percentage p due to LoS propagation.

        Parameters
        ----------
        d : float
            Path length.
        f : float
            Frequency in GHz.
        p : float
            Time percentage.
        b0 : float
            Reference time percentage for interpolation.
        w : float
            Water vapor density.
        T : float
            Temperature in Celsius.
        press : float
            Pressure in hPa.
        dlt : float
            Distance from transmitter to horizon.
        dlr : float
            Distance from receiver to horizon.

        Returns
        -------
        tuple
            Basic transmission loss due to free-space and atmospheric gases, and not exceeded for p% and b0% of the time.
        """
        """Calculate the basic transmission loss not exceeded for time percentage p due to LoS propagation."""
        # water vapor density
        rho = 7.5 + 2.5 * w

        # compute specific attenuation due to dry air and water vapor:
        [g_0, g_w] = p676_ga(f, press, rho, T, True)

        Ag = (g_0 + g_w) * d

        # Basic transmission loss due to free - space propagation and attenuation
        # by atmospheric gases
        Lbfsg = 92.4 + 20.0 * np.log10(f) + 20.0 * np.log10(d) + Ag  # P.452-18 eq. (8)

        # Corrections for multipath and focusing effects at p and b0
        Esp = 2.6 * (1 - np.exp(-0.1 * (dlt + dlr))) * np.log10(p / 50)
        Esb = 2.6 * (1 - np.exp(-0.1 * (dlt + dlr))) * np.log10(b0 / 50)

        # Basic transmission loss not exceeded for time percentage p % due to
        # LoS propagation
        Lb0p = Lbfsg + Esp

        # Basic transmission loss not exceeded for time percentage b0 % due to
        # LoS propagation
        Lb0b = Lbfsg + Esb

        return Lbfsg, Lb0p, Lb0b
    # pylint: disable=function-redefined
    # pylint: disable=arguments-renamed

    @staticmethod
    def closs_corr(f, d, h, zone, htg, hrg, ha_t, ha_r, dk_t, dk_r):
        """Apply clutter loss correction according to ITU-R P.452-16."""
        index1 = 1
        index2 = d.size

        htgc = htg
        hrgc = hrg

        Aht = 0
        Ahr = 0

        ha = ha_t
        dk = dk_t

        # empty ha_t/ha_r means no terminal clutter (as in the ITU MATLAB code)
        if np.size(ha) > 0 and ha > htg:

            Ffc = 0.25 + 0.375 * (1 + np.tanh(7.5 * (f - 0.5)))  # (57a)
            Aht = 10.25 * Ffc * \
                np.exp(-dk) * (1 - np.tanh(6 * (htg / ha - 0.625))) - \
                0.33  # (57)

            kk = np.nonzero(d >= dk)[0]

            if kk.size:
                index1 = kk[0] + 1
            else:
                index1 = d.size

            htgc = ha_t

        ha = ha_r
        dk = dk_r

        if np.size(ha) > 0 and ha > hrg:
            Ffc = 0.25 + 0.375 * (1 + np.tanh(7.5 * (f - 0.5)))  # (57a)
            Ahr = 10.25 * Ffc * \
                np.exp(-dk) * (1 - np.tanh(6 * (hrg / ha - 0.625))) - \
                0.33  # (57)

            kk = np.nonzero(d <= d[-1] - dk)[0]
            if kk.size:
                index2 = kk[-1] + 1
            else:
                index2 = 1

            hrgc = ha_r

        # Modify the path

        if (index2 - index1 <
                3):  # at least two points between the clutter at Tx and Rx sides
            error_message = "tl_p452: closs_corr: the sum of clutter nominal distances is larger than the path length."
            raise ValueError(error_message)

        dc = d[index1 - 1:index2] - d[index1 - 1]
        hc = h[index1 - 1:index2]
        zonec = zone[index1 - 1:index2]

        return dc, hc, zonec, htgc, hrgc, Aht, Ahr

    @staticmethod
    def longest_cont_dist(d, zone, zone_r):
        """Return the longest continuous distance in a given zone."""
        dm = 0

        if zone_r == 12:
            aux = (zone == 1) + (zone == 2)
        else:
            aux = zone == zone_r

        aux = np.append(0, np.append(aux, 0))
        aux = np.diff(aux)
        start = np.where(aux == 1)[0]
        stop = np.where(aux == -1)[0] - 1

        start = np.atleast_1d(start)
        stop = np.atleast_1d(stop)
        n = start.size

        for i in range(n):
            delta = 0
            if (d[stop[i]] < d[-1]):
                delta = delta + (d[stop[i] + 1] - d[stop[i]]) / 2.0

            if (d[start[i]] > 0):
                delta = delta + (d[stop[i]] - d[stop[i] - 1]) / 2.0

            dm = max(d[stop[i]] - d[start[i]] + delta, dm)

        return dm

    @staticmethod
    def beta0(phi, dtm, dlm):
        """Calculate the time percentage beta0 for anomalous propagation as per ITU-R P.452.

        Parameters
        ----------
        phi : float
            Latitude.
        dtm : float
            Longest continuous land path.
        dlm : float
            Longest continuous sea path.

        Returns
        -------
        float
            Time percentage beta0.
        """
        tau = 1 - np.exp(-(4.12 * 1e-4 * dlm ** 2.41))  # (3a)

        mu1 = (
            10 ** (-dtm / (16 - 6.6 * tau)) + 10 **
            (-5 * (0.496 + 0.354 * tau))
        ) ** 0.2

        indices = np.nonzero(mu1 > 1)
        mu1[indices] = 1

        if abs(phi) <= 70:
            mu4 = 10 ** ((-0.935 + 0.0176 * abs(phi)) * np.log10(mu1))
            b0 = 10 ** (-0.015 * abs(phi) + 1.67) * mu1 * mu4
        else:
            mu4 = 10 ^ (0.3 * np.log10(mu1))
            b0 = 4.17 * mu1 * mu4

        return b0

    @staticmethod
    def earth_rad_eff(DN):
        """Calculate the effective Earth radii (ae, ab) for the given refractivity lapse-rate DN."""
        k50 = 157 / (157 - DN)
        ae = 6371 * k50

        kbeta = 3

        ab = 6371 * kbeta

        return ae, ab

    @staticmethod
    def smooth_earth_heights(d, h, htg, hrg, ae, f):
        """Compute smooth Earth heights and related parameters for the path profile as per ITU-R P.452.

        Parameters
        ----------
        d : np.ndarray
            Distance array along the path.
        h : np.ndarray
            Height array along the path.
        htg : float
            Transmitter ground height.
        hrg : float
            Receiver ground height.
        ae : float
            Effective Earth radius.
        f : float
            Frequency in GHz.

        Returns
        -------
        tuple
            Smoothed heights and related parameters for the diffraction model.
        """
        n = d.size
        dtot = d[-1]

        # Tx and Rx antenna heights above mean sea level amsl(m)
        hts = h[0] + htg
        hrs = h[-1] + hrg

        # Section 5.1.6.2
        v1 = 0
        for ii in range(1, n):
            v1 = v1 + (d[ii] - d[ii - 1]) * (h[ii] + h[ii - 1])  # Eq(161)

        v2 = 0
        for ii in range(2, n):
            v2 = v2 + (d[ii] - d[ii - 1]) * (
                h[ii] * (
                    2 * d[ii] + d[ii - 1]
                    # Eq(162)
                ) + h[ii - 1] * (d[ii] + 2 * d[ii - 1])
            )

        hst = (2 * v1 * dtot - v2) / dtot ** 2  # Eq(163)
        hsr = (v2 - v1 * dtot) / dtot ** 2  # Eq(164)

        # Section 5.1.6.3
        HH = h - (hts * (dtot - d) + hrs * d) / dtot  # Eq(165d)
        hobs = max(HH[1:n - 1])  # Eq(165a)

        alpha_obt = max(HH[1:n - 1] / d[1:n - 1])  # Eq(165b)
        alpha_obr = max(HH[1:n - 1] / (dtot - d[1:n - 1]))  # Eq(165c)

        # Calculate provisional values for the Tx and Rx smooth surface heights
        denom_ab = alpha_obt + alpha_obr
        if denom_ab > 0:
            gt = alpha_obt / denom_ab  # Eq(166e)
            gr = alpha_obr / denom_ab  # Eq(166f)
        else:
            gt = 0.0
            gr = 0.0

        if hobs <= 0:
            hstp = hst
            hsrp = hsr
        else:
            hstp = hst - hobs * gt
            hsrp = hsr - hobs * gr

        # calculate the final values as required by the diffraction model
        if hstp >= h[0]:
            hstd = h[0]
        else:
            hstd = hstp

        if hsrp > h[-1]:
            hsrd = h[-1]
        else:
            hsrd = hsrp

        # Interfering antenna horizon elevation angle and distance
        ii = np.arange(1, n - 1)

        theta = 1000 * np.arctan((h[ii] - hts) /
                                 (1000 * d[ii]) - d[ii] / (2 * ae))

        # theta(theta < 0) = 0; % condition below equation(152)

        theta_t = max(theta)

        theta_td = 1000 * np.arctan((hrs - hts) /
                                    (1000 * dtot) - dtot / (2 * ae))
        theta_rd = 1000 * np.arctan((hts - hrs) /
                                    (1000 * dtot) - dtot / (2 * ae))

        if theta_t > theta_td:
            pathtype = 2  # transhorizon
        else:
            pathtype = 1  # los

        kindex = np.nonzero(theta == theta_t)

        lt = int(kindex[0][0]) + 1

        dlt = d[lt]

        # Interfered-with antenna horizon elevation angle and distance

        theta = 1000 * \
            np.arctan((h[ii] - hrs) / (1000 * (dtot - d[ii])) -
                      (dtot - d[ii]) / (2 * ae))

        # theta(theta < 0) = 0;

        theta_r = max(theta)

        kindex = np.nonzero(np.ravel(theta) == theta_r)
        lr = int(kindex[-1][-1]) + 1

        dlr = dtot - d[lr]

        if pathtype == 1:
            theta_t = theta_td
            theta_r = theta_rd

            ii = np.arange(1, n - 1)

            lamb = 0.3 / f
            Ce = 1 / ae

            nu = (h[ii] + 500 * Ce * d[ii] * (dtot - d[ii]) - (hts * (dtot - d[ii]) +
                  hrs * d[ii]) / dtot) * np.sqrt(0.002 * dtot / (lamb * d[ii] * (dtot - d[ii])))
            numax = max(nu)

            kindex = np.nonzero(nu == numax)
            lt = int(kindex[-1][-1]) + 1
            dlt = d[lt]
            dlr = dtot - dlt
            kindex = np.nonzero(dlr <= dtot - d[ii])
            lr = kindex[0][-1] + 1

        # Angular distance

        theta_tot = 1e3 * dtot / ae + theta_t + theta_r

        # Section 5.1.6.4 Ducting / layer-reflection model

        # Calculate the smooth-Earth heights at transmitter and receiver as
        # required for the roughness factor

        hst = min(hst, h[0])
        hsr = min(hsr, h[-1])

        # Slope of the smooth - Earth surface
        m = (hsr - hst) / dtot

        # The terminal effective heigts for the ducting / layer - reflection
        # model
        hte = htg + h[0] - hst
        hre = hrg + h[-1] - hsr

        ii = np.arange(lt, lr + 1)
        hm = max(h[ii] - (hst + m * d[ii]))

        return hst, hsr, hstd, hsrd, hte, hre, hm, dlt, dlr, theta_t, theta_r, theta_tot, pathtype

    @staticmethod
    def path_fraction(d, zone, zone_r):
        """Calculate the fraction of the path in a given zone as per ITU-R P.452.

        Parameters
        ----------
        d : np.ndarray
            Distance array along the path.
        zone : np.ndarray
            Zone type array.
        zone_r : int
            Zone type to search for.

        Returns
        -------
        float
            Fraction of the path in the specified zone.
        """
        dm = 0

        aux = np.nonzero(zone == zone_r)
        start = aux[0]  # actually find_intervals
        stop = aux[-1]
        start = np.atleast_1d(start)
        stop = np.atleast_1d(stop)

        n = start.size

        for i in range(n):
            delta = 0
            if (d(stop[1]) < d[-1]):
                delta = delta + (d(stop[i] + 1) - d(stop[i])) / 2.0

            if (d(start[i]) > 0):
                delta = delta + (d(stop[i]) - d(stop[i] - 1)) / 2.0

            dm = dm + d(stop[i]) - d(start[i]) + delta

        omega = dm / (d[-1] - d[0])

        return omega

    @staticmethod
    def pl_los(d, f, p, b0, w, T, press, dlt, dlr):
        """Calculate the basic transmission loss not exceeded for time percentage p due to LoS propagation.

        Parameters
        ----------
        d : float
            Path length.
        f : float
            Frequency in GHz.
        p : float
            Time percentage.
        b0 : float
            Reference time percentage for interpolation.
        w : float
            Water vapor density.
        T : float
            Temperature in Celsius.
        press : float
            Pressure in hPa.
        dlt : float
            Distance from transmitter to horizon.
        dlr : float
            Distance from receiver to horizon.

        Returns
        -------
        tuple
            Basic transmission loss due to free-space and atmospheric gases, and not exceeded for p% and b0% of the time.
        """
        # water vapor density
        rho = 7.5 + 2.5 * w

        # compute specific attenuation due to dry air and water vapor:
        [g_0, g_w] = p676_ga(f, press, rho, T, True)

        Ag = (g_0 + g_w) * d

        # Basic transmission loss due to free - space propagation and attenuation
        # by atmospheric gases
        Lbfsg = 92.4 + 20.0 * np.log10(f) + 20.0 * np.log10(d) + Ag  # P.452-18 eq. (8)

        # Corrections for multipath and focusing effects at p and b0
        Esp = 2.6 * (1 - np.exp(-0.1 * (dlt + dlr))) * np.log10(p / 50)
        Esb = 2.6 * (1 - np.exp(-0.1 * (dlt + dlr))) * np.log10(b0 / 50)

        # Basic transmission loss not exceeded for time percentage p % due to
        # LoS propagation
        Lb0p = Lbfsg + Esp

        # Basic transmission loss not exceeded for time percentage b0 % due to
        # LoS propagation
        Lb0b = Lbfsg + Esb

        return Lbfsg, Lb0p, Lb0b

    @staticmethod
    def tl_tropo(dtot, theta, f, p, T, press, N0, Gt, Gr):
        """
        Calculate the basic transmission loss due to troposcatter not exceeded for any time percentage p below 50.

        Parameters
        ----------
        dtot : float
            Total path length.
        theta : float
            Path inclination angle.
        f : float
            Frequency in GHz.
        p : float
            Time percentage.
        T : float
            Temperature in Celsius.
        press : float
            Pressure in hPa.
        N0 : float
            Surface refractivity.
        Gt : float
            Transmitter antenna gain.
        Gr : float
            Receiver antenna gain.

        Returns
        -------
        float
            Basic transmission loss due to troposcatter.
        """
        # Frequency dependent loss

        Lf = 25 * np.log10(f) - 2.5 * (np.log10(f / 2)) ** 2

        # aperture to  medium coupling loss(dB)
        Lc = 0.051 * np.exp(0.055 * (Gt + Gr))

        # gaseous absorbtion derived from equation (9) using rho = 3, g / m ^ 3 for the
        # whole path length

        rho = 3

        # compute specific attenuation due to dry air and water vapor:
        [g_0, g_w] = p676_ga(f, press, rho, T, True)

        Ag = (g_0 + g_w) * dtot

        # the basic transmission loss due to troposcatter not exceeded for any time
        # percentage p, below 50
        # is given

        Lbs = 190 + Lf + 20 * np.log10(dtot) + 0.573 * theta - \
            0.15 * N0 + Lc + Ag - 10.1 * (-np.log10(p / 50)) ** (0.7)
        return Lbs

    @staticmethod
    def tl_anomalous(
        dtot,
        dlt,
        dlr,
        dct,
        dcr,
        dlm,
        hts,
        hrs,
        hte,
        hre,
        hm,
        theta_t,
        theta_r,
        f,
        p,
        T,
        press,
        omega,
        ae,
        b0,
    ):
        """Calculate the basic transmission loss due to anomalous propagation (ducting/layer reflection).

        Parameters
        ----------
        dtot, dlt, dlr, dct, dcr, dlm, hts, hrs, hte, hre, hm, theta_t, theta_r, f, p, T, press, omega, ae, b0 : float
            Various path and environmental parameters as per ITU-R P.452.

        Returns
        -------
        float
            Basic transmission loss due to anomalous propagation.
        """
        Alf = 0

        if f < 0.5:
            Alf = 45.375 - 137.0 * f + 92.5 * f * f

        # site - shielding diffraction losses for the interfering and interfered -with
        # stations(48)

        theta_t1 = theta_t - 0.1 * dlt
        theta_r1 = theta_r - 0.1 * dlr

        Ast = 0
        Asr = 0

        if theta_t1 > 0:
            Ast = 20 * np.log10(
                1 + 0.361 * theta_t1 *
                np.sqrt(f * dlt),
            ) + 0.264 * theta_t1 * f ** (1 / 3)

        if theta_r1 > 0:
            Asr = 20 * np.log10(
                1 + 0.361 * theta_r1 *
                np.sqrt(f * dlr),
            ) + 0.264 * theta_r1 * f ** (1 / 3)

        # over - sea surface duct coupling correction for the interfering and
        # interfered-with stations(49) and (49a)
        Act = 0
        Acr = 0

        if dct <= 5:
            if dct <= dlt:
                if omega >= 0.75:
                    Act = -3 * np.exp(-0.25 * dct * dct) * \
                        (1 + np.tanh(0.07 * (50 - hts)))

        if dcr <= 5:
            if dcr <= dlr:
                if omega >= 0.75:
                    Acr = -3 * np.exp(-0.25 * dcr * dcr) * \
                        (1 + np.tanh(0.07 * (50 - hrs)))

        # specific attenuation(51)
        gamma_d = 5e-5 * ae * f ** (1 / 3)

        # angular distance(corrected where appropriate) (52 - 52a)

        theta_t1 = theta_t
        theta_r1 = theta_r

        if theta_t > 0.1 * dlt:
            theta_t1 = 0.1 * dlt

        if theta_r > 0.1 * dlr:
            theta_r1 = 0.1 * dlr

        theta1 = 1e3 * dtot / ae + theta_t1 + theta_r1

        dI = min(dtot - dlt - dlr, 40)

        mu3 = 1

        if hm > 10:
            mu3 = np.exp(-4.6e-5 * (hm - 10) * (43 + 6 * dI))

        tau = 1 - np.exp(-(4.12e-4 * dlm ** 2.41))

        epsilon = 3.5

        alpha = -0.6 - epsilon * 1e-9 * dtot ** (3.1) * tau

        if alpha < -3.4:
            alpha = -3.4
        # correction for path geometry:
        mu2 = (500 / ae * dtot ** 2 / (np.sqrt(hte) + np.sqrt(hre)) ** 2) ** alpha

        if mu2 > 1:
            mu2 = 1

        beta = b0 * mu2 * mu3

        # avoid division by zero when mu2 or mu3 collapse to 0
        beta = max(beta, np.finfo(float).eps)

        Gamma = 1.076 / (2.0058 - np.log10(beta)) ** 1.012 * np.exp(-(9.51 - 4.8 * \
                         np.log10(beta) + 0.198 * (np.log10(beta)) ** 2) * 1e-6 * dtot ** (1.13),)

        # time percentage variablity(cumulative distribution):
        Ap = -12 + (1.2 + 3.7e-3 * dtot) * \
            np.log10(p / beta) + 12 * (p / beta) ** Gamma

        # time percentage and angular - distance dependent losses within the
        # anomalous propagation mechanism
        Adp = gamma_d * theta1 + Ap

        # gaseous absorbtion derived from equation (9) using rho = 3 g / m ^ 3 for the
        # whole path length

        # water vapor density
        rho = 7.5 + 2.5 * omega

        # compute specific attenuation due to dry air and water vapor:
        [g_0, g_w] = p676_ga(f, press, rho, T, True)

        Ag = (g_0 + g_w) * dtot

        # total of fixed coupling losses(except for local clutter losses) between
        # the antennas and the anomalous propagation structure within the
        # atmosphere (47)
        Af = 102.45 + 20 * \
            np.log10(f) + 20 * np.log10(dlt + dlr) + \
            Alf + Ast + Asr + Act + Acr

        # total basic transmission loss occuring during periods of anomalaous
        # propagation

        Lba = Af + Adp + Ag

        return Lba

    @staticmethod
    def path_fraction_v2(d, zone, zone_r):
        """Fraction of a single path lying in radio-climatic zone ``zone_r``.

        Used instead of ``path_fraction`` when a zone profile is given. As
        P.452-18 sec. 3.2.1 asks, a zone change is placed midway between two
        points with different codes.

        Parameters
        ----------
        d : np.ndarray
            1-D distances along the path (km), increasing.
        zone : np.ndarray
            Zone code per point (1 = A1 coastal land, 2 = A2 inland, 3 = B sea).
        zone_r : int
            Zone whose fraction is wanted.

        Returns
        -------
        float
            Fraction of the path length in zone_r.
        """
        d = np.asarray(d, float)
        inside = np.asarray(zone) == zone_r
        if not inside.any():
            return 0.0
        mid = np.concatenate([[d[0]], (d[1:] + d[:-1]) / 2, [d[-1]]])
        owned = mid[1:] - mid[:-1]
        return float(owned[inside].sum() / (d[-1] - d[0]))

    @staticmethod
    def coast_distances(d, zone):
        """Distance over land from each terminal to the first sea point (km).

        Returns (dct, dcr) of P.452-18 eq. (49). With no sea on the path both
        are the path length, which keeps the over-sea coupling correction
        (dct, dcr <= 5 km) off.

        Parameters
        ----------
        d : np.ndarray
            1-D distances along the path (km), from the transmitter.
        zone : np.ndarray
            Zone code per point (3 = sea).

        Returns
        -------
        tuple
            (dct, dcr) in km.
        """
        d = np.asarray(d, float)
        sea = np.flatnonzero(np.asarray(zone) == 3)
        if sea.size == 0:
            return float(d[-1] - d[0]), float(d[-1] - d[0])
        i0, i1 = sea[0], sea[-1]
        dct = 0.0 if i0 == 0 else (d[i0] + d[i0 - 1]) / 2 - d[0]
        dcr = 0.0 if i1 == d.size - 1 else d[-1] - (d[i1] + d[i1 + 1]) / 2
        return float(dct), float(dcr)

    @staticmethod
    def dl_bull(d, h, hts, hrs, ap, f):
        """Calculate Bullington diffraction loss for a given path profile.

        Parameters
        ----------
        d : np.ndarray
            Distance array along the path.
        h : np.ndarray
            Height array along the path.
        hts : float
            Transmitter antenna height.
        hrs : float
            Receiver antenna height.
        ap : float
            Effective Earth radius.
        f : float
            Frequency in GHz.

        Returns
        -------
        float
            Bullington diffraction loss.
        """

        # Effective Earth curvature Ce(km ^ -1)
        Ce = 1 / ap

        # Wavelength in meters
        lamb = 0.3 / f

        # Complete path length
        dtot = d[-1] - d[0]

        # Find the intermediate profile point with the highest slope of the line
        # from the transmitter to the point

        di = d[1: -1]
        hi = h[1:- 1]

        Stim = np.max((hi + 500 * Ce * di * (dtot - di) - hts) / di)

        # Calculate the slope of the line from transmitter to receiver assuming a
        # LoS path
        Str = (hrs - hts) / dtot

        if Stim < Str:  # Case 1, Path is LoS

            # Find the intermediate profile point with the highest diffraction
            # parameter nu:
            numax = np.max(
                (
                    hi + 500 * Ce * di * (dtot - di) -
                    (hts * (dtot - di) + hrs * di) / dtot
                ) *
                np.sqrt(0.002 * dtot / (lamb * di * (dtot - di))),
            )

            Luc = 0
            if numax > -0.78:
                Luc = 6.9 + 20 * \
                    np.log10(np.sqrt((numax - 0.1) ** 2 + 1) + numax - 0.1)
        else:
            # Path is transhorizon
            # Find the intermediate profile pointwith the highest slope of the
            # line from the receiver to the point
            Srim = np.max(
                (hi + 500 * Ce * di * (dtot - di) - hrs) / (dtot - di),
            )

            # Calculate the distance of the Bullington point from the
            # transmitter:
            dbp = (hrs - hts + Srim * dtot) / (Stim + Srim)

            # Calculate the diffraction parameter, nub, for the Bullington
            # point
            nub = (hts + Stim * dbp - (hts * (dtot - dbp) + hrs * dbp) /
                   dtot) * np.sqrt(0.002 * dtot / (lamb * dbp * (dtot - dbp)))

            # The knife - edge loss for the Bullington point is given by
            Luc = 0
            if nub > -0.78:
                Luc = 6.9 + 20 * \
                    np.log10(np.sqrt((nub - 0.1) ** 2 + 1) + nub - 0.1)

        # For Luc calculated using either(17) or (21), Bullington diffraction loss
        # for the path is given by
        Lbull = Luc + (1 - np.exp(-Luc / 6.0)) * (10 + 0.02 * dtot)
        return Lbull

    @staticmethod
    def dl_se_ft_inner(epsr, sigma, d, hte, hre, adft, f):
        """Calculate the first-term part of the spherical-Earth diffraction loss for a given polarization and ground type.

        Parameters
        ----------
        epsr : float
            Relative permittivity of the ground.
        sigma : float
            Conductivity of the ground.
        d : float
            Path length.
        hte : float
            Transmitter antenna height.
        hre : float
            Receiver antenna height.
        adft : float
            Effective Earth radius for diffraction.
        f : float
            Frequency in GHz.

        Returns
        -------
        np.ndarray
            Spherical-Earth diffraction loss for horizontal and vertical polarizations.
        """
        # Normalized factor for surface admittance for horizontal (1) and vertical
        # (2) polarizations
        epsr, sigma, d, hte, hre, adft, f = (
            float(np.squeeze(x)) for x in (epsr, sigma, d, hte, hre, adft, f)
        )
        K = np.empty(2)
        K[0] = float(np.squeeze(0.036 * (adft * f) ** (-1 / 3) * (
            (epsr - 1) **
            2 + (18 * sigma / f) ** 2
        ) ** (-1 / 4)))
        K[1] = K[0] * (epsr ** 2 + (18 * sigma / f) ** 2) ** (1 / 2)

        # Earth ground / polarization parameter
        beta_dft = (1 + 1.6 * K ** 2 + 0.67 * K**4) / \
            (1 + 4.5 * K ** 2 + 1.53 * K ** 4)

        # Normalized distance
        X = 21.88 * beta_dft * (f / adft ** 2) ** (1 / 3) * d

        # Normalized transmitter and receiver heights
        Yt = 0.9575 * beta_dft * (f ** 2 / adft) ** (1 / 3) * hte
        Yr = 0.9575 * beta_dft * (f ** 2 / adft) ** (1 / 3) * hre

        # Calculate the distance term given by:
        Fx = np.empty(2)
        for ii in range(2):
            if X[ii] >= 1.6:
                Fx[ii] = 11 + 10 * np.log10(X[ii]) - 17.6 * X[ii]
            else:
                Fx[ii] = -20 * np.log10(X[ii]) - 5.6488 * (X[ii]) ** 1.425

        Bt = beta_dft * Yt
        Br = beta_dft * Yr

        GYt = np.empty(2)
        GYr = np.empty(2)

        for ii in range(2):
            if Bt[ii] > 2:
                GYt[ii] = 17.6 * (Bt[ii] - 1.1) ** 0.5 - 5 * \
                    np.log10(Bt[ii] - 1.1) - 8
            else:
                GYt[ii] = 20 * np.log10(Bt[ii] + 0.1 * Bt[ii] ** 3)

            if Br[ii] > 2:
                GYr[ii] = 17.6 * (Br[ii] - 1.1) ** 0.5 - 5 * \
                    np.log10(Br[ii] - 1.1) - 8
            else:
                GYr[ii] = 20 * np.log10(Br[ii] + 0.1 * Br[ii] ** 3)

            if GYr[ii] < 2 + 20 * np.log10(K[ii]):
                GYr[ii] = 2 + 20 * np.log10(K[ii])

            if GYt[ii] < 2 + 20 * np.log10(K[ii]):
                GYt[ii] = 2 + 20 * np.log10(K[ii])

        Ldft = -Fx - GYt - GYr

        return Ldft

    @staticmethod
    def dl_se_ft(d, hte, hre, adft, f, omega):
        """Calculate the first-term spherical-Earth diffraction loss over land and sea.

        Parameters
        ----------
        d : float
            Path length.
        hte : float
            Transmitter antenna height.
        hre : float
            Receiver antenna height.
        adft : float
            Effective Earth radius for diffraction.
        f : float
            Frequency in GHz.
        omega : float
            Fraction of path over sea.

        Returns
        -------
        np.ndarray
            Spherical-Earth diffraction loss for horizontal and vertical polarizations.
        """
        # First - term part of the spherical - Earth diffraction loss over land
        epsr = 22
        sigma = 0.003

        Ldft_land = PropagationClearAir.dl_se_ft_inner(
            epsr, sigma, d, hte, hre, adft, f,
        )

        # First - term part of the spherical - Earth diffraction loss over sea
        epsr = 80
        sigma = 5

        Ldft_sea = PropagationClearAir.dl_se_ft_inner(
            epsr, sigma, d, hte, hre, adft, f,
        )

        # First - term spherical diffraction loss
        Ldft = omega * Ldft_sea + (1 - omega) * Ldft_land

        return Ldft

    @staticmethod
    def dl_se(d, hte, hre, ap, f, omega):
        """Calculate the spherical-Earth diffraction loss for a given path.

        Parameters
        ----------
        d : float
            Path length.
        hte : float
            Transmitter antenna height.
        hre : float
            Receiver antenna height.
        ap : float
            Effective Earth radius.
        f : float
            Frequency in GHz.
        omega : float
            Fraction of path over sea.

        Returns
        -------
        np.ndarray
            Spherical-Earth diffraction loss for horizontal and vertical polarizations.
        """
        # Wavelength in meters
        lamb = 0.3 / f

        # Calculate the marginal LoS distance for a smooth path
        dlos = np.sqrt(2 * ap) * (np.sqrt(0.001 * hte) + np.sqrt(0.001 * hre))

        if d >= dlos:
            # calculate diffraction loss Ldft using the method in Sec.4.2.2.1 for
            # adft = ap and set Ldsph to Ldft
            Ldsph = PropagationClearAir.dl_se_ft(d, hte, hre, ap, f, omega)
        else:
            # calculate the smallest clearance between the curved - Earth path and
            # the ray between the antennas, hse
            c = (hte - hre) / (hte + hre)
            m = 250 * d * d / (ap * (hte + hre))

            b = 2 * np.sqrt((m + 1) / (3 * m)) * np.cos(
                np.pi / 3 +
                1 / 3 * np.arccos(3 * c / 2 * np.sqrt(3 * m / (m + 1) ** 3)),
            )

            dse1 = d / 2 * (1 + b)
            dse2 = d - dse1

            hse = (hte - 500 * dse1 * dse1 / ap) * dse2 + \
                (hre - 500 * dse2 * dse2 / ap) * dse1
            hse = hse / d

            # Calculate the required clearance for zero diffraction loss
            # guard against degenerate geometry (dse1 * dse2 < 0 when b > 1)
            hreq = 17.456 * np.sqrt(np.maximum(dse1 * dse2 * lamb / d, 0.0))

            if hse > hreq:
                Ldsph = np.array([0, 0])
            else:
                # calculate the modified effective Earth radius aem, which gives
                # marginal LoS at distance d
                aem = 500 * (d / (np.sqrt(hte) + np.sqrt(hre)))**2

                # Use the method in Sec.4.2.2.1 for adft ) aem to obtain Ldft
                Ldft = PropagationClearAir.dl_se_ft(d, hte, hre, aem, f, omega)

                if (Ldft < 0).any():
                    Ldsph = np.array([0, 0])
                else:
                    Ldsph = (1 - hse / hreq) * Ldft

        return Ldsph

    @staticmethod
    def dl_delta_bull(d, h, hts, hrs, hstd, hsrd, ap, f, omega, g=None):
        """Calculate the general diffraction loss using the Bullington and spherical-Earth methods.

        ``g`` is the profile with representative clutter heights (P.452-18
        eq. 6e). When given, it replaces ``h`` only in the Bullington loss of
        the actual path (sec. 4.2.1/4.2.3); hstd and hsrd still come from the
        bare terrain.

        Parameters
        ----------
        d : np.ndarray
            Distance array along the path.
        h : np.ndarray
            Height array along the path.
        hts : float
            Transmitter antenna height.
        hrs : float
            Receiver antenna height.
        hstd : float
            Transmitter antenna height above ground.
        hsrd : float
            Receiver antenna height above ground.
        ap : float
            Effective Earth radius.
        f : float
            Frequency in GHz.
        omega : float
            Fraction of path over sea.
        g : np.ndarray, optional
            Profile with clutter heights, for the actual-path Bullington loss.

        Returns
        -------
        np.ndarray
            General diffraction loss for horizontal and vertical polarizations.
        """
        # Use the method in 4.2 .1 for the actual terrain profile and antenna
        # heights.Set the resulting Bullington diffraction loss for the actual
        # path to Lbulla
        Lbulla = float(np.ravel(PropagationClearAir.dl_bull(d, h if g is None else g, hts, hrs, ap, f))[0])

        # Use the method in 4.2.1 for a second time, with all profile heights hi
        # set to zero and modified antenna heights given by
        hts1 = hts - hstd
        hrs1 = hrs - hsrd
        h1 = np.zeros(h.size)

        # where hstd and hsrd are given in 5.1 .6.3 of Attachment 2. Set the
        # resulting Bullington diffraction loss for this smooth path to Lbulls
        Lbulls = float(np.ravel(PropagationClearAir.dl_bull(d, h1, hts1, hrs1, ap, f))[0])

        # Use the method in 4.2.2 to calculate the spherical - Earth diffraction loss
        # for the actual path length (dtot) with
        hte = hts1
        hre = hrs1
        dtot = d[-1] - d[0]

        Ldsph = PropagationClearAir.dl_se(dtot, hte, hre, ap, f, omega)

        # Diffraction loss for the general paht is now given by
        Ld = np.empty(2)
        Ld[0] = Lbulla + max(Ldsph[0] - Lbulls, 0)
        Ld[1] = Lbulla + max(Ldsph[1] - Lbulls, 0)

        return Ld

    @staticmethod
    def dl_p(d, h, hts, hrs, hstd, hsrd, f, omega, p, b0, DN, g=None):
        """Calculate the diffraction loss not exceeded for a given time percentage using ITU-R P.452.

        Parameters
        ----------
        d : np.ndarray
            Distance array along the path.
        h : np.ndarray
            Height array along the path.
        hts : float
            Transmitter antenna height.
        hrs : float
            Receiver antenna height.
        hstd : float
            Transmitter antenna height above ground.
        hsrd : float
            Receiver antenna height above ground.
        f : float
            Frequency in GHz.
        omega : float
            Fraction of path over sea.
        p : float
            Time percentage.
        b0 : float
            Reference time percentage for interpolation.
        DN : float
            Surface refractivity lapse-rate.
        g : np.ndarray, optional
            Profile with clutter heights (see dl_delta_bull).

        Returns
        -------
        tuple
            Diffraction loss not exceeded for p% of the time and for 50% of the time.
        """
        # Use the method in 4.2.3 to calculate diffraction loss Ld for effective
        # Earth radius ap = ae as given by equation(6a). Set median diffractino
        # loss to Ldp50

        [ae, ab] = PropagationClearAir.earth_rad_eff(DN)

        ap = ae

        Ld50 = PropagationClearAir.dl_delta_bull(
            d, h, hts, hrs, hstd, hsrd, ap, f, omega, g,
        )

        if p == 50:
            Ldp = Ld50
        elif p < 50:
            # Use the method in 4.2.3 to calculate diffraction loss Ld for effective
            # Earth radius ap = abeta, as given in equation(6b).Set diffraction loss
            # not exceeded for beta0 % time Ldb = Ld
            ap = ab

            Ldb = PropagationClearAir.dl_delta_bull(
                d, h, hts, hrs, hstd, hsrd, ap, f, omega, g,
            )

            # Compute the interpolation factor Fi
            if p > b0:
                Fi = inv_cum_norm(p / 100) / inv_cum_norm(b0 / 100)
            else:
                Fi = 1

            # The diffraction loss Ldp not exceeded for p of time is now given
            # by
            Ldp = Ld50 + Fi * (Ldb - Ld50)

        return Ldp, Ld50

    def get_path_loss(
        self,
        params: Parameters,
        frequency: float,
        path: PropagationPath,
        station_a_gains,
        station_b_gains,
    ) -> np.array:
        """Wrapper function for the get_loss method to fit the Propagation ABC class interface
        Calculates the loss between station_a and station_b

        Parameters
        ----------
        params : Parameters
            Simulation parameters needed for the propagation class
        frequency: float
            Center frequency
        station_a : StationManager
            StationManager container representing the system station
        station_b : StationManager
            StationManager container representing the IMT station
        station_a_gains: np.ndarray defaults to None
            System antenna gains
        station_b_gains: np.ndarray defaults to None
            IMT antenna gains

        Returns
        -------
        np.array
            Return an array station_a.num_stations x station_b.num_stations with the path loss
            between each station
        """
        if self.model_params.override_from_db:
            return self._precomputed_path_loss(params, path)
        if getattr(self.model_params, "per_link_terrain", False):
            return self._per_link_terrain_path_loss(params, frequency, path, station_a_gains, station_b_gains)

        masked_distance = path.mtx_to_masked(path.sta_a.geom.get_3d_distance_to(
            path.sta_b.geom,
        )) * (1e-3)  # P.452 expects Kms
        frequency_array = frequency * \
            np.ones(masked_distance.shape) * (1e-3)  # P.452 expects GHz
        # FIXME: Why always station_b?
        masked_indoor_stations = path.sta_b_to_masked(path.sta_b.indoor)
        # FIXME: Why station b -> station a?
        masked_elevation = path.mtx_to_masked(
            path.sta_b.geom.get_local_elevation(path.sta_a.geom).T
        )

        if params.imt.interfered_with:
            tx_gain = path.mtx_to_masked(station_a_gains)
            rx_gain = path.mtx_to_masked(np.swapaxes(station_b_gains, 0, 1))
        else:
            tx_gain = path.mtx_to_masked(np.swapaxes(station_b_gains, 0, 1))
            rx_gain = path.mtx_to_masked(station_a_gains)

        masked_loss = self.get_loss(
            masked_distance,
            frequency_array,
            masked_indoor_stations,
            masked_elevation,
            tx_gain,
            rx_gain,
        )

        return path.from_masked_mtx(masked_loss)

    def _terrain_grid(self, params):
        """The profile_raster GeoTIFF, opened once (relative paths: to the parameter file)."""
        grid = getattr(self, "_per_link_grid", None)
        if grid is None:
            import os
            from sharc.propagation.real_terrain.grade_raster import GridRaster
            raster = self.model_params.profile_raster
            if not os.path.isabs(raster):
                base = os.path.dirname(os.path.abspath(getattr(params, "file_name", "") or "."))
                if os.path.exists(os.path.join(base, raster)):
                    raster = os.path.join(base, raster)
            grid = self._per_link_grid = GridRaster(raster)
        return grid

    @staticmethod
    def _stations_lat_lon(params, geom):
        """Latitude/longitude [deg] of stations from the simulator's global coordinates.

        The global frame is the (spherical-Earth) ENU frame at the IMT topology centre.
        """
        from sharc.support.geometry import ENUReferenceFrame
        topo = params.imt.topology
        if topo.central_latitude is None or topo.central_longitude is None:
            raise ValueError("param_p452.per_link_terrain needs imt.topology.central_latitude/longitude")
        frame = ENUReferenceFrame(lat=np.array([float(topo.central_latitude)]),
                                  lon=np.array([float(topo.central_longitude)]),
                                  alt=np.array([float(topo.central_altitude or 0.0)]))
        pts = np.stack([geom.x_global, geom.y_global, geom.z_global], axis=-1).astype(float)
        ecef = frame.to_ecef.apply_points_permutation(pts)[0]
        r = np.linalg.norm(ecef, axis=-1)
        return np.degrees(np.arcsin(ecef[:, 2] / r)), np.degrees(np.arctan2(ecef[:, 1], ecef[:, 0]))

    def _per_link_terrain_path_loss(self, params, frequency, path, station_a_gains, station_b_gains):
        """P.452 over the real terrain profile of every path (param_p452.per_link_terrain).

        The profile starts at the interferer (the transmitter "t" of P.452): the IMT
        station when IMT interferes, the system station otherwise. One P.452 call per
        path, as in ParametersDatabase.compute_terrain, with the model's random draws.
        """
        grid = self._terrain_grid(params)
        lat_a, lon_a = self._stations_lat_lon(params, path.sta_a.geom)
        lat_b, lon_b = self._stations_lat_lon(params, path.sta_b.geom)
        ia = path.sta_a_to_masked(np.arange(path.sta_a.num_stations))
        ib = path.sta_b_to_masked(np.arange(path.sta_b.num_stations))
        indoor = path.sta_b_to_masked(path.sta_b.indoor)
        elevation = path.mtx_to_masked(path.sta_b.geom.get_local_elevation(path.sta_a.geom).T)

        def per_path(g):
            g = np.asarray(g, dtype=float)
            return g.mean(axis=tuple(range(1, g.ndim))) if g.ndim > 1 else g

        if station_a_gains is None or station_b_gains is None:
            tx_gain = rx_gain = np.zeros(len(ia))
        elif params.imt.interfered_with:
            tx_gain = per_path(path.mtx_to_masked(station_a_gains))
            rx_gain = per_path(path.mtx_to_masked(np.swapaxes(station_b_gains, 0, 1)))
        else:
            tx_gain = per_path(path.mtx_to_masked(np.swapaxes(station_b_gains, 0, 1)))
            rx_gain = per_path(path.mtx_to_masked(station_a_gains))

        step_m = float(self.model_params.profile_step_m or 100.0)
        r_earth_km = 6371.0
        mp = self.model_params
        saved = {k: getattr(mp, k, None) for k in ("terrain_d", "terrain_h")}
        loss = np.empty(len(ia))
        try:
            for k in range(len(ia)):
                # transmitter -> receiver
                if params.imt.interfered_with:
                    t_lat, t_lon, r_lat, r_lon = lat_a[ia[k]], lon_a[ia[k]], lat_b[ib[k]], lon_b[ib[k]]
                else:
                    t_lat, t_lon, r_lat, r_lon = lat_b[ib[k]], lon_b[ib[k]], lat_a[ia[k]], lon_a[ia[k]]
                p1, p2 = np.radians(t_lat), np.radians(r_lat)
                dl = np.radians(r_lon - t_lon)
                hav = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
                d_km = max(2 * r_earth_km * np.arcsin(np.sqrt(min(1.0, hav))), 1e-3)
                n = max(5, int(np.ceil(d_km * 1000.0 / step_m)) + 1)
                h = grid.sample(np.linspace(t_lat, r_lat, n), np.linspace(t_lon, r_lon, n), "bilinear")
                mp.terrain_d = np.linspace(0.0, d_km, n)
                mp.terrain_h = np.maximum(np.nan_to_num(np.asarray(h, dtype=float)), 0.0)
                loss[k] = float(np.ravel(self.get_loss(
                    np.array([d_km]), np.array([frequency * 1e-3]), np.array([indoor[k]]),
                    np.array([elevation[k]]), np.array([tx_gain[k]]), np.array([rx_gain[k]]),
                ))[0])
        finally:
            for key, val in saved.items():
                setattr(mp, key, val)
        return path.from_masked_mtx(loss)

    @staticmethod
    def _precomputed_path_loss(params: Parameters, path: PropagationPath) -> np.ndarray:
        """Path losses precomputed per database BS, for the current subset.

        Shaped (n_system, n_bs). The losses were computed once, over each
        station's real terrain profile, without antenna gains and with a
        single draw of any random component of the model.
        """
        database = getattr(params, "database", None)
        if database is None or not database.is_loaded or database.data is None \
                or "path_loss_p452" not in database.data.columns:
            raise ValueError(
                "param_p452.override_from_db needs the P.452 losses precomputed from the "
                "base-station database (database.use_real_terrain with from_db_topology_countries)")
        if path.sta_b.station_type is not StationType.IMT_BS or path.sta_a.num_stations != 1:
            raise NotImplementedError(
                "P.452 losses from the database are per base station: they need a single "
                "system station and the IMT base stations (downlink, IMT interfering)")
        loss = database.data["path_loss_p452"].to_numpy(dtype=float)
        if loss.size != path.sta_b.num_stations:
            raise ValueError("P.452 losses from the database do not match the base stations")
        return loss[np.newaxis, :]

    # pylint: disable=arguments-differ
    @dispatch(np.ndarray, np.ndarray, np.ndarray,
              np.ndarray, np.ndarray, np.ndarray)
    def get_loss(
        self, distance: np.ndarray, frequency: np.ndarray,
        indoor_stations: np.ndarray, elevation: np.ndarray,
        tx_gain: np.ndarray, rx_gain: np.ndarray,
    ) -> np.array:
        """Calculates the loss according to P.452

        Parameters
        ----------
        distance : np.ndarray
            Distance array between stations in KMs
        frequency : np.ndarray
            Frequency array for the links
        indoor_stations : np.ndarray
            Whether the rx stations are indoor
        elevation : np.ndarray
            elevation angle between stations
        tx_gain: np.ndarray
            transmitter antenna gains
        rx_gain: np.ndarray
            receiver antenna gains

        Returns
        -------
        np.array
            array of losses
        """
        frequency = np.unique(frequency)
        if len(frequency) > 1:
            error_message = "different frequencies not supported in P.452"
            raise ValueError(error_message)

        # TODO: Remove unecessary assignments
        Ph = np.asarray(self.model_params.atmospheric_pressure)
        T = np.asarray(self.model_params.air_temperature)
        Dct = np.asarray(self.model_params.Dct)
        Dcr = np.asarray(self.model_params.Dcr)
        Hte = np.asarray(self.model_params.Hte)
        Hre = np.asarray(self.model_params.Hre)
        N0 = np.asarray(self.model_params.N0)
        deltaN = np.asarray(self.model_params.delta_N)
        if self.model_params.percentage_p == 'RANDOM':
            p = 50 * self.random_number_gen.rand(distance.size)
        else:
            p = float(self.model_params.percentage_p) * np.ones(distance.size)

        tx_lat = self.model_params.tx_lat
        rx_lat = self.model_params.rx_lat

        tx_gain = np.ravel(tx_gain)
        rx_gain = np.ravel(rx_gain)

        # Path profile. A terrain profile may be set on the model parameters
        # (terrain_d in km from the transmitter, terrain_h in m; optionally
        # terrain_g, the profile with clutter heights, and terrain_zone, the
        # radio-climatic zone of each point): every link then uses it,
        # stretched to its own distance. Otherwise, a profile without
        # obstacles (section 4.5.4, step 1).
        terrain_d = getattr(self.model_params, "terrain_d", None)
        terrain_h = getattr(self.model_params, "terrain_h", None)
        terrain_g = getattr(self.model_params, "terrain_g", None)
        terrain_zone = getattr(self.model_params, "terrain_zone", None)
        use_profile = (
            terrain_d is not None and terrain_h is not None
            and len(terrain_d) > 1 and len(terrain_h) == len(terrain_d)
        )
        num_dists = distance.size
        g = None
        if use_profile:
            terrain_d = np.asarray(terrain_d, dtype=float)
            profile_length = terrain_d.size
            d = np.outer(np.ravel(distance) / terrain_d[-1], terrain_d)
            h = np.tile(np.asarray(terrain_h, dtype=float), (num_dists, 1))
            if terrain_g is not None:
                g = np.tile(np.asarray(terrain_g, dtype=float), (num_dists, 1))
        else:
            terrain_zone = None
            profile_length = 100
            d = np.empty([num_dists, profile_length])
            for ii in range(num_dists):
                d[ii, :] = np.linspace(0, np.ravel(distance)[ii], profile_length)

            h = np.zeros(d.shape)

        ha_t = []
        ha_r = []
        dk_t = []
        dk_r = []

        # Compute the path profile parameters
        # Path center latitude
        phi_path = (tx_lat + rx_lat) / 2

        # Compute dtm - the longest continuous land(inland + coastal) section of the great - circle path(km)
        # Compute  dlm - the longest continuous inland section of the
        # great-circle path (km)

        dtm = np.empty(num_dists)
        dlm = np.empty(num_dists)

        if terrain_zone is not None:
            zone = np.asarray(terrain_zone, dtype=float)
        else:
            zone = np.ones(profile_length) * 2
        for index in range(num_dists):

            zone_r = 12
            dtm[index] = self.longest_cont_dist(d[index, :], zone, zone_r)

            zone_r = 2
            dlm[index] = self.longest_cont_dist(d[index, :], zone, zone_r)

        # compute beta0
        b0 = self.beta0(phi_path, dtm, dlm)
        [ae, ab] = self.earth_rad_eff(deltaN)

        # Compute the path fraction over sea
        if terrain_zone is not None:
            omega = np.array([self.path_fraction_v2(d[k, :], zone, 3) for k in range(num_dists)])
        else:
            omega = self.path_fraction(d.transpose(), zone, 3)

        # Modify the path according to Section 4.5.4, Step 1 and compute clutter losses
        # only if not isempty ha_t and ha_r
        # [dc, hc, zonec, htgc, hrgc, Aht, Ahr] = self.closs_corr(f, d, h, zone, Hte, Hre, ha_t, ha_r, dk_t, dk_r)

        Lb = np.empty([num_dists])

        # Effective Earth curvature Ce(km ^ -1)
        Ce = 1 / ae

        # Wavelength in meters

        # Calculate an interpolation factor Fj to take account of the path angular
        # distance(58)
        THETA = 0.3
        KSI = 0.8

        for ii in range(num_dists):
            [dc, hc, zonec, htg, hrg, Aht, Ahr] = self.closs_corr(
                frequency, d[ii, :], h[ii, :], zone, Hte, Hre, ha_t, ha_r, dk_t, dk_r,
            )
            d[ii, :] = dc
            h[ii, :] = hc

            [
                hst, hsr, hstd, hsrd, hte, hre, hm, dlt,
                dlr, theta_t, theta_r, theta, pathtype,
            ] = self.smooth_earth_heights(d[ii, :], h[ii, :], htg, hrg, ae, frequency)

            dtot = d[ii, -1] - d[ii, 0]

            # Tx and Rx antenna heights above mean sea level amsl(m)
            hts = hc[0] + htg
            hrs = hc[-1] + hrg

            # Find the intermediate profile point with the highest slope of the line
            # from the transmitter to the point

            if len(d[ii]) < 4:
                error_message = "tl_p452: path profile requires at least 4 points."
                raise ValueError(error_message)

            di = d[ii, 1: -1]
            hi = h[ii, 1: -1]

            Stim = max((hi + 500 * Ce * di * (dtot - di) - hts) / di)

            # Calculate the slope of the line from transmitter to receiver assuming a
            # LoS path
            Str = (hrs - hts) / dtot

            # changed the definition for Fj on 15DEC16.
            # Fj = 1.0 - 0.5 * (1.0 + tanh(3.0 * KSI * (theta - THETA) / THETA))
            Fj = 1.0 - 0.5 * (1.0 + np.tanh(3.0 * KSI * (Stim - Str) / THETA))

            # Calculate an interpolation factor, Fk, to take account of the great
            # circle path distance:
            dsw = 20
            kappa = 0.5

            Fk = 1.0 - 0.5 * (1.0 + np.tanh(3.0 * kappa * (dtot - dsw) / dsw))

            [Lbfsg, Lb0p, Lb0b] = self.pl_los(
                dtot, frequency, p[ii], b0[ii], omega[ii], T, Ph, dlt, dlr,
            )

            [Ldp,
             Ld50] = self.dl_p(d[ii],
                               h[ii],
                               hts,
                               hrs,
                               hstd,
                               hsrd,
                               frequency,
                               omega[ii],
                               p[ii],
                               b0[ii],
                               deltaN,
                               None if g is None else g[ii],
                               )

            # The median basic transmission loss associated with diffraction Eq
            # (43)
            Lbd50 = Lbfsg + Ld50

            # The basic tranmission loss associated with diffraction not
            # exceeded for p % time Eq(44)
            Lbd = Lb0p + Ldp

            # A notional minimum basic transmission loss associated with LoS
            # propagation and over-sea sub-path diffraction
            Lminb0p = Lb0p + (1 - omega[ii]) * Ldp

            if p[ii] >= b0[ii]:
                Fi = inv_cum_norm(p[ii] / 100) / inv_cum_norm(b0[ii] / 100)
                Lminb0p = Lbd50 + (Lb0b + (1 - omega[ii]) * Ldp - Lbd50) * Fi

            # Calculate a notional minimum basic transmission loss associated with LoS
            # and transhorizon signal enhancements
            eta = 2.5

            Lba = self.tl_anomalous(
                dtot,
                dlt,
                dlr,
                Dct,
                Dcr,
                dlm[ii],
                hts,
                hrs,
                hte,
                hre,
                hm,
                theta_t,
                theta_r,
                frequency,
                p[ii],
                T,
                Ph,
                omega[ii],
                ae,
                b0[ii],
            )

            Lminbap = eta * np.log(np.exp(Lba / eta) + np.exp(Lb0p / eta))

            # Calculate a notional basic transmission loss associated with diffraction
            # and LoS or ducting / layer reflection enhancements
            Lbda = Lbd
            if (Lbd >= Lminbap).any():
                Lbda = Lminbap + (Lbd - Lminbap) * Fk

            # Calculate a modified basic transmission loss, which takes diffraction and
            # LoS or ducting / layer - reflection enhancements into account
            Lbam = Lbda + (Lminb0p - Lbda) * Fj

            # Calculate the basic transmission loss due to troposcatter not exceeded
            # for any time percantage p
            Lbs = self.tl_tropo(
                dtot, theta, frequency,
                p[ii], T, Ph, N0, tx_gain[ii], rx_gain[ii],
            )

            # Calculate the final transmission loss not exceeded for p % time
            Lb_pol = -5 * np.log10(
                10 ** (-0.2 * Lbs) +
                10 ** (-0.2 * Lbam),
            ) + Aht + Ahr

            if (self.model_params.polarization).lower() == "horizontal":
                Lb[ii] = Lb_pol[0]
            elif (self.model_params.polarization).lower() == "vertical":
                Lb[ii] = Lb_pol[1]
            else:
                error_message = "invalid polarization"
                raise ValueError(error_message)

        if self.model_params.clutter_loss:
            clutter_loss = self.clutter.get_loss(
                frequency=frequency * 1000,
                distance=distance * 1000,
                clutter_scenario="terrestrial",  # Always terrestrial for P.452
                clutter_type=self.model_params.clutter_type
            )
        else:
            clutter_loss = np.zeros(distance.shape)

#        building_loss = self.building_loss * indoor_stations
        b_loss = np.transpose(
            self.building_entry.get_loss(frequency, elevation),
        )
        building_loss = b_loss * indoor_stations
        lb_new = Lb + clutter_loss + building_loss

        return lb_new
