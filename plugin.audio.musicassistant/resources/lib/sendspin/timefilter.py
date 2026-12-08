"""Sendspin time filter: maps the server clock onto this device's clock.

A two-dimensional Kalman filter over clock offset and drift, implemented
exactly as the Sendspin specification's "Clock synchronization" section
describes (parameter values are the spec's recommended ones). All times are
microseconds.
"""
import math

PROCESS_STD_DEV = 0.0
DRIFT_PROCESS_STD_DEV = 1e-11
FORGET_FACTOR = 2.0
ADAPTIVE_CUTOFF = 3.0
MIN_SAMPLES = 100
DRIFT_SIGNIFICANCE_THRESHOLD = 2.0
MAX_ERROR_SCALE = 0.5


def _round(x):
    """Round half away from zero, as the spec requires."""
    return int(math.floor(x + 0.5)) if x >= 0 else -int(math.floor(-x + 0.5))


def _div2(x):
    """Integer division by 2 truncating toward zero."""
    return int(x / 2) if x < 0 else x // 2


def measurement_from(t1, t2, t3, t4):
    """(measurement, max_error, time_added) from one client/time exchange."""
    return _div2((t2 - t1) + (t3 - t4)), _div2((t4 - t1) - (t3 - t2)), t4


class TimeFilter:
    def __init__(self):
        self.reset()

    def reset(self):
        self.offset = 0.0
        self.drift = 0.0
        self.p_oo = math.inf
        self.p_od = 0.0
        self.p_dd = 0.0
        self.last_update = 0
        self.count = 0
        self.use_drift = False

    def update(self, measurement, max_error, time_added):
        """Feed one measurement. Returns False if it was discarded."""
        if time_added <= self.last_update or max_error <= 0:
            return False
        dt = time_added - self.last_update
        self.last_update = time_added
        r = (MAX_ERROR_SCALE * max_error) ** 2

        if self.count == 0:
            self.offset, self.p_oo, self.drift, self.count = float(measurement), r, 0.0, 1
            return True
        if self.count == 1:
            self.drift = (measurement - self.offset) / dt
            self.p_dd = (self.p_oo + r) / dt ** 2
            self.offset, self.p_oo, self.count = float(measurement), r, 2
            return True

        offset_p = self.offset + self.drift * dt
        p_oo_p = self.p_oo + 2 * self.p_od * dt + self.p_dd * dt ** 2 + PROCESS_STD_DEV ** 2 * dt
        p_od_p = self.p_od + self.p_dd * dt
        p_dd_p = self.p_dd + DRIFT_PROCESS_STD_DEV ** 2 * dt

        y = measurement - offset_p
        if self.count < MIN_SAMPLES:
            self.count += 1
        elif abs(y) > ADAPTIVE_CUTOFF * max_error:
            f = FORGET_FACTOR ** 2
            p_oo_p, p_od_p, p_dd_p = p_oo_p * f, p_od_p * f, p_dd_p * f

        s = p_oo_p + r
        k_o, k_d = p_oo_p / s, p_od_p / s
        self.offset = offset_p + k_o * y
        self.drift = self.drift + k_d * y
        self.p_oo = p_oo_p - k_o * p_oo_p
        self.p_od = p_od_p - k_d * p_oo_p
        self.p_dd = p_dd_p - k_d * p_od_p
        self.use_drift = self.drift ** 2 > DRIFT_SIGNIFICANCE_THRESHOLD ** 2 * self.p_dd
        return True

    @property
    def ready(self):
        return self.count >= 1

    @property
    def error_us(self):
        """Standard deviation of the offset estimate (µs)."""
        return math.sqrt(self.p_oo) if self.p_oo != math.inf else math.inf

    def _d(self):
        return self.drift if self.use_drift else 0.0

    def server_time(self, t_client):
        return t_client + _round(self.offset + self._d() * (t_client - self.last_update))

    def client_time(self, t_server):
        d = self._d()
        return _round((t_server - self.offset + d * self.last_update) / (1 + d))
