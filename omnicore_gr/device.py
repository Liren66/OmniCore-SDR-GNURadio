# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import logging
import os
from pathlib import Path
import re
import sys
from threading import Event, RLock, Thread
from weakref import WeakKeyDictionary, WeakValueDictionary

from . import _och

_EVENT_HINTS = {
    _och.EVENT_TRANSPORT: "USB link/transport error",
    _och.EVENT_TX_ERROR: "TX packet header/sequence error",
    _och.EVENT_TX_LATE: "scheduled tx_time missed; packet arrived at FPGA too late",
    _och.EVENT_TX_UNDERFLOW: "FPGA DAC ran out of TX samples (upstream too slow or starved)",
    _och.EVENT_RX_LATE: "scheduled RX command time missed",
    _och.EVENT_TIME_INVALIDATED: "hardware timebase reset after clock/sample-rate change",
    _och.EVENT_RX_GAP: "FPGA RX sample gap (hardware overflow)",
}


def _configure_logger():
    logger = logging.getLogger("omnicore_gr")
    if not getattr(logger, "_omnicore_configured", False):
        level_name = os.environ.get("OMNICORE_GR_LOG_LEVEL", "INFO").strip().upper()
        level = getattr(logging, level_name, logging.INFO)
        if not isinstance(level, int):
            level = logging.INFO
        logger.setLevel(level)
        if not logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("[OmniCore][%(levelname)s] %(message)s"))
            logger.addHandler(handler)
            logger.propagate = False
        logger._omnicore_configured = True
    return logger


_LOGGER = _configure_logger()

# AD9361 limits matching OmniCore Host bindings/common/Mapping.hpp & configuration.cpp.
# OCH 1.1.3+ enables automatic 4-tier decimation/interpolation Kaiser FIR for <= 61.44 MSPS
# (4x tier <= 20 MSPS unlocks rates down to ceil(25 MHz / 48) = 520,834 Hz; FIR-off floor is 2,083,334 Hz).
# OCH 1.1.0+ supports single-channel 1R1T overclock above 61.44 MSPS up to 122.88 MSPS.
# OCH 1.1.2+ extends internal LO range to 47 MHz..6.2 GHz; external LO stays 70 MHz..4 GHz per UG-570.
MIN_SAMPLE_RATE = 520_834
MIN_NO_FIR_SAMPLE_RATE = 2_083_334
MAX_STANDARD_SAMPLE_RATE = 61_440_000
MAX_SAMPLE_RATE = 122_880_000
MIN_FREQUENCY = 47_000_000
MAX_FREQUENCY = 6_200_000_000
MIN_LEGACY_FREQUENCY = 70_000_000
MAX_LEGACY_FREQUENCY = 6_000_000_000
MIN_EXT_LO_FREQUENCY = 70_000_000
MAX_EXT_LO_FREQUENCY = 4_000_000_000
MIN_BANDWIDTH = 200_000
MAX_BANDWIDTH = 56_000_000
RX_GAIN_MIN = -3
TX_ATTEN_MIN = 0.0
TX_ATTEN_MAX = 89.75
TX_ATTEN_STEP = 0.25

_SIGNAL_SOURCES = {"internal": _och.SOURCE_INTERNAL, "external": _och.SOURCE_EXTERNAL}
_TIME_SOURCES = {
    "none": _och.TIME_SOURCE_NONE,
    "external": _och.TIME_SOURCE_EXTERNAL,
    "internal": _och.TIME_SOURCE_INTERNAL,
    "sync": _och.TIME_SOURCE_SYNC,
}
_SYNC_MODES = {"chain": _och.SYNC_CHAIN, "common": _och.SYNC_COMMON}

_registry_lock = RLock()
_graphs = WeakKeyDictionary()
_unscoped = WeakValueDictionary()


def rx_gain_max(rx_frequency_hz):
    """Return the AD9361 manual RX gain table upper limit (dB) for the given LO."""
    freq = float(rx_frequency_hz)
    if freq <= 1_300_000_000:
        return 73
    if freq <= 4_000_000_000:
        return 71
    return 62


def clamp_rx_gain(gain, rx_frequency_hz):
    """Round and clamp manual RX gain to the AD9361 band limit; returns (value, changed)."""
    rounded = int(round(float(gain)))
    upper = rx_gain_max(rx_frequency_hz)
    clamped = max(RX_GAIN_MIN, min(upper, rounded))
    return clamped, clamped != gain


def quantize_tx_attenuation(attenuation):
    """Clamp TX attenuation to [0, 89.75] dB in 0.25 dB steps; returns (value, changed)."""
    val = float(attenuation)
    clamped = max(TX_ATTEN_MIN, min(TX_ATTEN_MAX, val))
    quantized = round(clamped / TX_ATTEN_STEP) * TX_ATTEN_STEP
    return quantized, quantized != val


def validate_rf_frequency(frequency_hz, lo_source=_och.SOURCE_INTERNAL, label="LO frequency"):
    """Validate and round RF LO frequency (47 MHz..6.2 GHz internal; 70 MHz..4 GHz external)."""
    src = _parse_signal_source(lo_source, "lo_source")
    freq = int(round(float(frequency_hz)))
    if src == _och.SOURCE_EXTERNAL:
        if not MIN_EXT_LO_FREQUENCY <= freq <= MAX_EXT_LO_FREQUENCY:
            raise ValueError(
                f"External {label} must be {MIN_EXT_LO_FREQUENCY}..{MAX_EXT_LO_FREQUENCY} Hz "
                f"(70 MHz..4 GHz nominal RF), got {frequency_hz!r}"
            )
    elif not MIN_FREQUENCY <= freq <= MAX_FREQUENCY:
        raise ValueError(
            f"{label} must be {MIN_FREQUENCY}..{MAX_FREQUENCY} Hz (47 MHz..6.2 GHz), got {frequency_hz!r}"
        )
    return freq


def validate_bandwidth(bandwidth_hz, label="RF bandwidth"):
    """Validate and round analog RF bandwidth (200 kHz..56 MHz)."""
    bw = int(round(float(bandwidth_hz)))
    if not MIN_BANDWIDTH <= bw <= MAX_BANDWIDTH:
        raise ValueError(
            f"{label} must be {MIN_BANDWIDTH}..{MAX_BANDWIDTH} Hz (200 kHz..56 MHz), got {bandwidth_hz!r}"
        )
    return bw


def _parse_signal_source(value, name="source"):
    if isinstance(value, int) and value in (0, 1):
        return value
    key = str(value).strip().lower()
    if key not in _SIGNAL_SOURCES:
        raise ValueError(f"{name} must be 'internal' or 'external', got {value!r}")
    return _SIGNAL_SOURCES[key]


def _parse_time_source(value):
    if isinstance(value, int) and value in (0, 1, 2, 3):
        return value
    key = str(value).strip().lower()
    if key not in _TIME_SOURCES:
        raise ValueError(f"time_source must be one of {tuple(_TIME_SOURCES)}, got {value!r}")
    return _TIME_SOURCES[key]


def _parse_sync_mode(value):
    if isinstance(value, int) and value in (0, 1):
        return value
    key = str(value).strip().lower()
    if key not in _SYNC_MODES:
        raise ValueError(f"sync mode must be 'chain' or 'common', got {value!r}")
    return _SYNC_MODES[key]


def _parse_fir_mode(value):
    if value is None:
        return "auto"
    if isinstance(value, bool):
        return "auto" if value else "off"
    key = str(value).strip().lower()
    if key in ("", "auto", "default", "on", "true", "1"):
        return "auto"
    if key in ("off", "false", "0", "bypass", "disabled", "none"):
        return "off"
    raise ValueError(f"fir_mode must be 'auto' or 'off', got {value!r}")


_FTR_INT_RE = re.compile(r"^[+-]?\d+$")


def read_ftr(path_or_text, *, coefficients_only=False):
    """Parse an ADI AD9361 .ftr filter file or string into {'rx': ..., 'tx': ...} specs.

    Matches OmniCore Host's FTR validation rules (int16 taps in 16..128 step 16,
    mask=3, factor in {1,2,4}, RX gain in {-12,-6,0,6} dB, TX gain in {-6,0} dB,
    TX factor 1 <= 64 taps). Profile clock/bandwidth lines (RTX/RRX/BWTX/BWRX) are
    rejected unless coefficients_only=True.
    """
    if isinstance(path_or_text, Path):
        raw_text = path_or_text.read_text(encoding="utf-8-sig")
    else:
        s = str(path_or_text)
        if "\n" not in s and "\r" not in s and Path(s).is_file():
            raw_text = Path(s).read_text(encoding="utf-8-sig")
        else:
            raw_text = s.lstrip("\ufeff")

    if len(raw_text.encode("utf-8")) > 256 * 1024:
        raise ValueError("FTR content exceeds 256 KiB limit")

    headers = {}
    ignored_profile = []
    coef_rows = []
    col_count = None

    for lineno, raw_line in enumerate(raw_text.splitlines(), 1):
        if len(raw_line) > 4096:
            raise ValueError(f"FTR line {lineno} exceeds 4096 bytes")
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        first = line.split()[0]
        if first in ("TX", "RX"):
            if coef_rows:
                raise ValueError(f"FTR line {lineno}: {first} header must appear before coefficients")
            if first in headers:
                raise ValueError(f"FTR line {lineno}: duplicate {first} header")
            tokens = line.split()
            role = "INT" if first == "TX" else "DEC"
            if (len(tokens) != 6 or tokens[2] != "GAIN" or tokens[4] != role or
                    not _FTR_INT_RE.match(tokens[1]) or not _FTR_INT_RE.match(tokens[3]) or
                    not _FTR_INT_RE.match(tokens[5])):
                raise ValueError(f"FTR line {lineno}: invalid {first} header syntax: {line!r}")
            mask, gain_db, factor = int(tokens[1]), int(tokens[3]), int(tokens[5])
            if mask != 3:
                raise ValueError(f"FTR line {lineno}: {first} channel mask must be 3 (both physical channels)")
            if factor not in (1, 2, 4):
                raise ValueError(f"FTR line {lineno}: {first} factor must be 1, 2, or 4")
            valid_gains = (-6, 0) if first == "TX" else (-12, -6, 0, 6)
            if gain_db not in valid_gains:
                raise ValueError(f"FTR line {lineno}: unsupported {first} GAIN {gain_db} dB")
            headers[first.lower()] = {"factor": factor, "gain_db": gain_db}
            continue

        if first in ("RTX", "RRX", "BWTX", "BWRX"):
            if coef_rows:
                raise ValueError(f"FTR line {lineno}: {first} must appear before coefficients")
            tokens = line.split()
            expected_n = 7 if first in ("RTX", "RRX") else 2
            if len(tokens) != expected_n or not all(_FTR_INT_RE.match(tok) and int(tok) > 0 for tok in tokens[1:]):
                raise ValueError(f"FTR line {lineno}: invalid {first} field")
            if not coefficients_only:
                raise ValueError(
                    f"FTR contains {first} clock/bandwidth profile field; pass coefficients_only=True "
                    "to load only FIR taps/factor/gain and configure sample_rate/bandwidth explicitly"
                )
            ignored_profile.append(first)
            continue

        parts = [p.strip() for p in line.split(",")] if "," in line else line.split()
        if len(parts) not in (1, 2) or not all(_FTR_INT_RE.match(p) for p in parts):
            raise ValueError(f"FTR line {lineno}: invalid coefficient row {line!r}")
        if col_count is None:
            col_count = len(parts)
        elif len(parts) != col_count:
            raise ValueError(f"FTR line {lineno}: cannot mix 1-column and 2-column coefficient rows")
        vals = [int(p) for p in parts]
        if any(v < -32768 or v > 32767 for v in vals):
            raise ValueError(f"FTR line {lineno}: coefficient out of int16 range (-32768..32767)")
        coef_rows.append(vals)

    if not headers or not coef_rows:
        raise ValueError("FTR file must contain at least one RX/TX header and 16..128 coefficients")
    if col_count == 2 and ("tx" not in headers or "rx" not in headers):
        raise ValueError("Two-column FTR files must declare both TX and RX headers (column 1 = TX, column 2 = RX)")
    if col_count == 1 and len(headers) != 1:
        raise ValueError("Single-column FTR files must declare exactly one direction header (RX or TX)")

    taps = len(coef_rows)
    if not (16 <= taps <= 128 and taps % 16 == 0):
        raise ValueError(f"FTR tap count must be 16..128 in multiples of 16, got {taps}")
    if "tx" in headers and headers["tx"]["factor"] == 1 and taps > 64:
        raise ValueError("TX FIR with factor 1 permits at most 64 taps")

    out = {}
    if col_count == 2:
        out["tx"] = {**headers["tx"], "tap_count": taps, "coefficients": [r[0] for r in coef_rows]}
        out["rx"] = {**headers["rx"], "tap_count": taps, "coefficients": [r[1] for r in coef_rows]}
    else:
        only_dir = next(iter(headers))
        out[only_dir] = {**headers[only_dir], "tap_count": taps, "coefficients": [r[0] for r in coef_rows]}
    if ignored_profile:
        out["ignored_profile_fields"] = ignored_profile
    return out


def _struct_to_dict(obj):
    out = {}
    for field_name, _ in obj._fields_:
        if field_name in ("struct_size", "reserved", "reserved0", "reserved_event", "pad"):
            continue
        val = getattr(obj, field_name)
        if isinstance(val, bytes):
            val = val.decode(errors="replace")
        elif isinstance(val, C.Array):
            val = list(val)
        out[field_name] = val
    return out


def attach(block, serial, sample_rate, iq_bits, graph, *,
           reference_source="internal", time_source="none",
           rx_lo_source="internal", tx_lo_source="internal",
           rx_dc_correction=None, rx_iq_correction=None, pps_enabled=None,
           fir_mode="auto"):
    """Collect both channel masks before the scheduler starts either worker."""
    serial = serial.strip()
    ref_val = _parse_signal_source(reference_source, "reference_source")
    time_val = _parse_time_source(time_source)
    rx_lo_val = _parse_signal_source(rx_lo_source, "rx_lo_source")
    tx_lo_val = _parse_signal_source(tx_lo_source, "tx_lo_source")
    fir_val = _parse_fir_mode(fir_mode)

    with _registry_lock:
        radios = _unscoped if graph is None else _graphs.get(graph)
        if radios is None:
            radios = WeakValueDictionary()
            _graphs[graph] = radios
        radio = radios.get(serial)
        if radio is None:
            radio = Device(
                serial, sample_rate, iq_bits,
                reference_source=ref_val, time_source=time_val,
                rx_lo_source=rx_lo_val, tx_lo_source=tx_lo_val,
                rx_dc_correction=rx_dc_correction, rx_iq_correction=rx_iq_correction,
                pps_enabled=pps_enabled, fir_mode=fir_val,
            )
            radios[serial] = radio
        else:
            if (radio.sample_rate, radio.iq_bits) != (int(sample_rate), iq_bits):
                raise ValueError("Source and Sink on the same OmniCore must use the same sample rate and USB IQ precision")
            radio._merge_options(
                reference_source=ref_val, time_source=time_val,
                rx_lo_source=rx_lo_val, tx_lo_source=tx_lo_val,
                rx_dc_correction=rx_dc_correction, rx_iq_correction=rx_iq_correction,
                pps_enabled=pps_enabled, fir_mode=fir_val,
            )
        radio.register(block)
        return radio


class Device:
    """One shared AD9361 configuration and USB handle per physical radio."""

    def __init__(self, serial="", sample_rate=4_000_000, iq_bits=12, *,
                 reference_source="internal", time_source="none",
                 rx_lo_source="internal", tx_lo_source="internal",
                 rx_dc_correction=None, rx_iq_correction=None, pps_enabled=None,
                 fir_mode="auto"):
        self.serial = serial
        self.sample_rate = int(sample_rate)
        self._fir_mode = _parse_fir_mode(fir_mode)
        if not MIN_SAMPLE_RATE <= self.sample_rate <= MAX_SAMPLE_RATE or iq_bits not in (8, 12):
            raise ValueError(
                f"Sample rate must be {MIN_SAMPLE_RATE}..{MAX_SAMPLE_RATE} Hz and iq_bits must be 8 or 12"
            )
        if self._fir_mode == "off" and self.sample_rate < MIN_NO_FIR_SAMPLE_RATE:
            raise ValueError(
                f"Sample rates below {MIN_NO_FIR_SAMPLE_RATE} Hz (down to {MIN_SAMPLE_RATE} Hz) "
                "require AD9361 hardware FIR decimation/interpolation (fir_mode='auto')"
            )
        self.iq_bits = iq_bits
        self.actual_sample_rate = None
        self.device_info = None
        self._reference_source = _parse_signal_source(reference_source, "reference_source")
        self._time_source = _parse_time_source(time_source)
        self._rx_lo_source = _parse_signal_source(rx_lo_source, "rx_lo_source")
        self._tx_lo_source = _parse_signal_source(tx_lo_source, "tx_lo_source")
        self._rx_dc_correction = None if rx_dc_correction is None else bool(rx_dc_correction)
        self._rx_iq_correction = None if rx_iq_correction is None else bool(rx_iq_correction)
        self._pps_enabled = None if pps_enabled is None else bool(pps_enabled)
        self._manual_fir_loaded = False
        self._fir_off_applied = False

        self._blocks = WeakValueDictionary()
        self._lock = RLock()
        self._handle = _och.Handle()
        self._explicit_open = False
        self._streams = {}
        self._stream_args = {}
        self._last_config = None
        self._event_thread = None
        self._event_stop = Event()
        self._tx_burst_ack = Event()

    def display_serial(self):
        if isinstance(self.device_info, dict) and self.device_info.get("serial"):
            return self.device_info["serial"]
        return self.serial or "auto"

    def stream_args(self, direction):
        return self._stream_args.get(direction)

    def _merge_options(self, *, reference_source, time_source, rx_lo_source, tx_lo_source,
                       rx_dc_correction, rx_iq_correction, pps_enabled, fir_mode="auto"):
        with self._lock:
            if reference_source != _och.SOURCE_INTERNAL:
                if self._reference_source != _och.SOURCE_INTERNAL and self._reference_source != reference_source:
                    raise ValueError("Conflicting reference_source on shared OmniCore Device")
                self._reference_source = reference_source
            if time_source != _och.TIME_SOURCE_NONE:
                if self._time_source != _och.TIME_SOURCE_NONE and self._time_source != time_source:
                    raise ValueError("Conflicting time_source on shared OmniCore Device")
                self._time_source = time_source
            if rx_lo_source != _och.SOURCE_INTERNAL:
                self._rx_lo_source = rx_lo_source
            if tx_lo_source != _och.SOURCE_INTERNAL:
                self._tx_lo_source = tx_lo_source
            if rx_dc_correction is not None:
                self._rx_dc_correction = bool(rx_dc_correction)
            if rx_iq_correction is not None:
                self._rx_iq_correction = bool(rx_iq_correction)
            if pps_enabled is not None:
                if self._pps_enabled is not None and self._pps_enabled != bool(pps_enabled):
                    raise ValueError("Conflicting pps_enabled on shared OmniCore Device")
                self._pps_enabled = bool(pps_enabled)
            fir_val = _parse_fir_mode(fir_mode)
            if fir_val == "off":
                if self.sample_rate < MIN_NO_FIR_SAMPLE_RATE and not self._manual_fir_loaded:
                    raise ValueError(
                        f"Sample rates below {MIN_NO_FIR_SAMPLE_RATE} Hz (down to {MIN_SAMPLE_RATE} Hz) "
                        "require AD9361 hardware FIR decimation/interpolation (fir_mode='auto')"
                    )
                self._fir_mode = "off"

    def register(self, block):
        with self._lock:
            if self._handle or block.direction in self._blocks:
                raise ValueError("Use at most one Source and one Sink per OmniCore Device")
            if self.sample_rate > MAX_STANDARD_SAMPLE_RATE and getattr(block, "mask", 1) == 3:
                raise ValueError(
                    f"Sample rates above {MAX_STANDARD_SAMPLE_RATE} Hz (up to {MAX_SAMPLE_RATE} Hz) "
                    "require single-channel 1R1T mode (mask 1 or 2, not 3)"
                )
            self._blocks[block.direction] = block

    def _reconfigure_reasons(self, new_cfg):
        prev = self._last_config
        if prev is None or not self._streams:
            return []
        reasons = []
        if new_cfg.sample_rate != prev.sample_rate:
            reasons.append(f"sample_rate={new_cfg.sample_rate} Hz ({new_cfg.sample_rate / 1e6:.3f} MS/s)")
        if new_cfg.rx_bandwidth != prev.rx_bandwidth:
            reasons.append(f"rx_bandwidth={new_cfg.rx_bandwidth} Hz ({new_cfg.rx_bandwidth / 1e6:.3f} MHz)")
        if new_cfg.tx_bandwidth != prev.tx_bandwidth:
            reasons.append(f"tx_bandwidth={new_cfg.tx_bandwidth} Hz ({new_cfg.tx_bandwidth / 1e6:.3f} MHz)")
        if new_cfg.rx_agc != prev.rx_agc:
            reasons.append(f"rx_agc={new_cfg.rx_agc}")
        if _och.TX in self._streams and new_cfg.tx_frequency != prev.tx_frequency:
            reasons.append(f"tx_frequency={new_cfg.tx_frequency} Hz ({new_cfg.tx_frequency / 1e6:.3f} MHz)")
        return reasons

    def _is_full_reconfigure(self, new_cfg):
        return bool(self._reconfigure_reasons(new_cfg))

    def _run_reconfigure(self, reason, fn):
        active_blocks = list(self._blocks.values()) if self._streams else []
        for block in active_blocks:
            if hasattr(block, "_begin_reconfigure"):
                block._begin_reconfigure()
        ok = False
        try:
            res = fn()
            ok = True
            return res
        finally:
            for block in active_blocks:
                if hasattr(block, "_end_reconfigure"):
                    block._end_reconfigure(reason=reason, ok=ok)

    def _configure(self):
        cfg = _och.Config()
        self.api.default_config(C.byref(cfg))
        cfg.sample_rate, cfg.usb_iq_bits = self.sample_rate, self.iq_bits
        cfg.rx_mask = cfg.tx_mask = 0
        for block in self._blocks.values():
            block.apply_config(cfg)
        if cfg.sample_rate > MAX_STANDARD_SAMPLE_RATE:
            if cfg.rx_mask == 3 or cfg.tx_mask == 3:
                raise ValueError(
                    f"Sample rates above {MAX_STANDARD_SAMPLE_RATE} Hz (up to {MAX_SAMPLE_RATE} Hz) "
                    "require single-channel 1R1T mode (mask 1 or 2, not 3)"
                )
            if getattr(self.api, "version_tuple", (1, 1, 0)) < (1, 1, 0):
                raise RuntimeError(
                    f"Sample rates above 61.44 MS/s require OmniCore Host >= 1.1.0 and overclock_122m=1 firmware "
                    f"(found OCH {getattr(self.api, 'version_str', 'unknown')})"
                )
        if cfg.usb_iq_bits == 8 and (cfg.rx_mask != 3 or cfg.tx_mask != 3):
            if getattr(self.api, "version_tuple", (1, 1, 0)) < (1, 1, 0):
                raise RuntimeError(
                    f"8-bit USB IQ on non-2T2R channel modes requires OmniCore Host >= 1.1.0 and iq8_all_modes=1 "
                    f"firmware (found OCH {getattr(self.api, 'version_str', 'unknown')})"
                )
        if self._rx_lo_source == _och.SOURCE_EXTERNAL and cfg.rx_mask:
            validate_rf_frequency(cfg.rx_frequency, _och.SOURCE_EXTERNAL, "RX LO frequency")
        if self._tx_lo_source == _och.SOURCE_EXTERNAL and cfg.tx_mask:
            validate_rf_frequency(cfg.tx_frequency, _och.SOURCE_EXTERNAL, "TX LO frequency")
        extended_rx = bool(cfg.rx_mask) and not (MIN_LEGACY_FREQUENCY <= cfg.rx_frequency <= MAX_LEGACY_FREQUENCY)
        extended_tx = bool(cfg.tx_mask) and not (MIN_LEGACY_FREQUENCY <= cfg.tx_frequency <= MAX_LEGACY_FREQUENCY)
        if (extended_rx or extended_tx) and getattr(self.api, "version_tuple", (1, 1, 2)) < (1, 1, 2):
            raise RuntimeError(
                f"LO frequencies in 47..70 MHz or 6.0..6.2 GHz require OmniCore Host >= 1.1.2 and firmware "
                f"v2026.12.26+ (found OCH {getattr(self.api, 'version_str', 'unknown')})"
            )
        if cfg.sample_rate < MIN_NO_FIR_SAMPLE_RATE and not self._manual_fir_loaded:
            if self._fir_mode == "off":
                raise ValueError(
                    f"Sample rates below {MIN_NO_FIR_SAMPLE_RATE} Hz (down to {MIN_SAMPLE_RATE} Hz) "
                    "require AD9361 hardware FIR decimation/interpolation (fir_mode='auto')"
                )
            if getattr(self.api, "version_tuple", (1, 1, 3)) < (1, 1, 3):
                raise RuntimeError(
                    f"Sample rates in {MIN_SAMPLE_RATE}..{MIN_NO_FIR_SAMPLE_RATE - 1} Hz require OmniCore Host "
                    f">= 1.1.3 automatic 4x FIR (or manual 4x FIR via Device.set_fir); found OCH "
                    f"{getattr(self.api, 'version_str', 'unknown')}"
                )
        reasons = self._reconfigure_reasons(cfg)

        def apply():
            self.api.check(self.api.configure(self._handle, C.byref(cfg)), "configure")
            self.api.check(self.api.get_config(self._handle, C.byref(cfg)), "get_config")
            self._last_config = _och.Config.from_buffer_copy(cfg)
            self.actual_sample_rate = cfg.sample_rate
            if (self._fir_mode == "off" and not self._manual_fir_loaded and not self._fir_off_applied
                    and cfg.sample_rate <= MAX_STANDARD_SAMPLE_RATE
                    and getattr(self.api, "version_tuple", (1, 1, 3)) >= (1, 1, 3)):
                fn = getattr(self.api, "set_fir_enabled", None)
                if fn is not None:
                    self.api.check(fn(self._handle, 0, 0), "set_fir_enabled")
                    self._fir_off_applied = True

        if reasons:
            self._run_reconfigure(", ".join(reasons), apply)
        else:
            apply()

    def _apply_device_options(self):
        if self._reference_source != _och.SOURCE_INTERNAL:
            self.set_reference_source(self._reference_source)
        if self._time_source != _och.TIME_SOURCE_NONE:
            self.set_time_source(self._time_source)
        if self._rx_lo_source != _och.SOURCE_INTERNAL:
            self.set_rx_lo_source(self._rx_lo_source)
        if self._tx_lo_source != _och.SOURCE_INTERNAL:
            self.set_tx_lo_source(self._tx_lo_source)
        if self._rx_dc_correction is not None:
            self.set_rx_dc_correction(self._rx_dc_correction)
        if self._rx_iq_correction is not None:
            self.set_rx_iq_correction(self._rx_iq_correction)
        if self._pps_enabled is not None:
            self.set_pps_enabled(self._pps_enabled)

    def _poll_events(self):
        poll = getattr(self.api, "poll_event", None)
        if poll is None:
            return
        reported_error = False
        ev = _och.Event()
        while not self._event_stop.is_set():
            handle = self._handle
            if not handle:
                return
            ev.struct_size = C.sizeof(_och.Event)
            rc = poll(handle, C.byref(ev), 100)
            if rc == _och.TIMEOUT:
                continue
            if rc != _och.OK:
                if not reported_error and not self._event_stop.is_set():
                    detail = (self.api.last_error() or b"").decode(errors="replace")
                    _LOGGER.warning("OmniCore [%s]: event polling stopped (%s): %s",
                                    self.serial or "auto", rc, detail)
                    reported_error = True
                if self._event_stop.wait(0.05):
                    return
                continue
            reported_error = False
            if ev.type == _och.EVENT_TX_BURST_ACK:
                self._tx_burst_ack.set()
            msg = ev.message.decode(errors="replace").strip()
            name = _och.EVENT_NAMES.get(ev.type, f"event_{ev.type}")
            count_part = f" x{ev.count}" if ev.count > 1 else ""
            hint = _EVENT_HINTS.get(ev.type, "")
            hint_part = f" ({hint})" if hint else ""
            detail = f"[EVENT: {name}{count_part}] serial={self.display_serial()}{hint_part}"
            if msg:
                detail = f"{detail}: {msg}"
            if ev.type in (_och.EVENT_TRANSPORT, _och.EVENT_TX_ERROR):
                _LOGGER.error("%s", detail)
            elif ev.type in (_och.EVENT_DEVICE, _och.EVENT_TX_LATE, _och.EVENT_TX_UNDERFLOW,
                             _och.EVENT_RX_LATE, _och.EVENT_TIME_INVALIDATED):
                _LOGGER.warning("%s", detail)
            else:
                _LOGGER.debug("%s", detail)

    def _start_event_thread(self):
        if getattr(self.api, "poll_event", None) is None:
            return
        if self._event_thread is not None and self._event_thread.is_alive():
            return
        self._event_stop.clear()
        self._event_thread = Thread(target=self._poll_events, name="OmniCore events", daemon=True)
        self._event_thread.start()

    def _stop_event_thread(self):
        self._event_stop.set()
        if self._event_thread is not None and self._event_thread.is_alive():
            self._event_thread.join(timeout=1.0)
        self._event_thread = None

    def clear_tx_burst_ack(self):
        self._tx_burst_ack.clear()

    def wait_tx_burst_ack(self, timeout=0.2):
        if self._event_thread is None or not self._event_thread.is_alive():
            return False
        return self._tx_burst_ack.wait(timeout)

    def _open_handle(self):
        self.api = _och.api()
        if self._handle:
            return
        serial = self.serial.encode("utf-8") if self.serial else None
        self.api.check(self.api.open(serial, C.byref(self._handle)), "open")
        try:
            get_info = getattr(self.api, "get_info", None)
            if get_info is not None:
                info = _och.DeviceInfo(struct_size=C.sizeof(_och.DeviceInfo))
                self.api.check(get_info(self._handle, C.byref(info)), "get_info")
                if info.abi_version != _och.ABI_VERSION:
                    raise RuntimeError(
                        f"Expected OmniCore Host ABI {_och.ABI_VERSION}, found ABI {info.abi_version}"
                    )
                self.device_info = _struct_to_dict(info)
            self._configure()
            self._apply_device_options()
            self._start_event_thread()
            rate = self.actual_sample_rate or self.sample_rate
            _LOGGER.info(
                "[DEVICE OPEN] serial=%s | OCH=%s | rate=%.6f MS/s | iq=%d-bit | fir=%s",
                self.display_serial(), getattr(self.api, "version_str", "unknown"),
                rate / 1e6, self.iq_bits, "custom" if self._manual_fir_loaded else self._fir_mode,
            )
        except Exception:
            self._close_handle()
            raise

    def _close_handle(self):
        self._stop_event_thread()
        if self._handle:
            handle = self._handle
            self._handle = _och.Handle()
            self._last_config = None
            self._fir_off_applied = False
            self._manual_fir_loaded = False
            self.api.check(self.api.close(handle), "close")

    def open(self):
        """Explicitly open and configure the device handle prior to streaming."""
        with self._lock:
            self._open_handle()
            self._explicit_open = True

    def close(self):
        """Close an explicitly opened device handle when no streams are active."""
        with self._lock:
            self._explicit_open = False
            if not self._streams:
                self._close_handle()

    def set_rf(self, block, settings):
        with self._lock:
            previous = block.settings
            block.settings = settings
            if self._handle and previous != settings:
                try:
                    self._configure()
                except Exception:
                    block.settings = previous
                    raise

    def set_sample_rate(self, sample_rate):
        rate = int(sample_rate)
        if not MIN_SAMPLE_RATE <= rate <= MAX_SAMPLE_RATE:
            raise ValueError(f"Sample rate must be in {MIN_SAMPLE_RATE}..{MAX_SAMPLE_RATE} Hz")
        with self._lock:
            if rate < MIN_NO_FIR_SAMPLE_RATE and self._fir_mode == "off" and not self._manual_fir_loaded:
                raise ValueError(
                    f"Sample rates below {MIN_NO_FIR_SAMPLE_RATE} Hz (down to {MIN_SAMPLE_RATE} Hz) "
                    "require AD9361 hardware FIR decimation/interpolation (fir_mode='auto')"
                )
            if rate > MAX_STANDARD_SAMPLE_RATE and any(getattr(b, "mask", 1) == 3 for b in self._blocks.values()):
                raise ValueError(
                    f"Sample rates above {MAX_STANDARD_SAMPLE_RATE} Hz (up to {MAX_SAMPLE_RATE} Hz) "
                    "require single-channel 1R1T mode (mask 1 or 2, not 3)"
                )
            previous, self.sample_rate = self.sample_rate, rate
            if self._handle and previous != rate:
                try:
                    self._configure()
                except Exception:
                    self.sample_rate = previous
                    raise

    def open_stream(self, direction, *, transfer_bytes=0, usb_queue_depth=0, host_buffer_bytes=0,
                    start_flags=0, num_samples=0, start_time=0):
        with self._lock:
            self.api = _och.api()
            if direction in self._streams:
                raise RuntimeError("Stream is already open")
            try:
                if not self._handle:
                    self._open_handle()
                args = _och.StreamArgs()
                self.api.default_stream_args(C.byref(args), direction)
                args.format = _och.FC32
                if transfer_bytes:
                    tbytes = int(transfer_bytes)
                    if not 16384 <= tbytes <= 1048576 or tbytes % 16384:
                        raise ValueError("transfer_bytes must be a multiple of 16384 in 16384..1048576")
                    args.transfer_bytes = tbytes
                if usb_queue_depth:
                    qdepth = int(usb_queue_depth)
                    if not 2 <= qdepth <= 128:
                        raise ValueError("usb_queue_depth must be 2..128")
                    args.usb_queue_depth = qdepth
                if host_buffer_bytes:
                    hbytes = int(host_buffer_bytes)
                    if hbytes < args.transfer_bytes * 4 or hbytes > (512 << 20):
                        raise ValueError("host_buffer_bytes must be >= 4 * transfer_bytes and <= 512 MiB")
                    args.host_buffer_bytes = hbytes
                if start_flags:
                    args.start_flags = int(start_flags)
                if num_samples:
                    args.num_samples = int(num_samples)
                if start_time:
                    t = int(start_time)
                    args.start_time_lo = t & 0xFFFFFFFF
                    args.start_time_hi = (t >> 32) & 0xFFFFFFFF

                stream = _och.Handle()
                self.api.check(self.api.create_stream(self._handle, C.byref(args), C.byref(stream)), "create_stream")
                self._streams[direction] = stream
                self._stream_args[direction] = (args.transfer_bytes, args.usb_queue_depth, args.host_buffer_bytes)
                initial_stats = self.stats(stream)
                if direction == _och.RX:
                    self.api.check(self.api.start(stream), "start RX")
                return stream, args.transfer_bytes, initial_stats
            except Exception:
                self.close_stream(direction)
                raise

    def stats(self, stream):
        stats = _och.Stats(struct_size=C.sizeof(_och.Stats))
        self.api.check(self.api.get_stats(stream, C.byref(stats)), "get_stats")
        return {name: getattr(stats, name) for name, _ in stats._fields_[2:]}

    def close_stream(self, direction, final_stats=None):
        with self._lock:
            stream = self._streams.pop(direction, None)
            self._stream_args.pop(direction, None)
            try:
                if stream:
                    try:
                        if final_stats is not None:
                            final_stats.update(self.stats(stream))
                    finally:
                        # Destroy stops the stream, joins its worker and releases it.
                        self.api.check(self.api.destroy_stream(stream), "destroy_stream")
            finally:
                if self._handle and not self._streams and not self._explicit_open:
                    self._close_handle()

    def _require_handle(self):
        if not self._handle:
            self._open_handle()
            self._explicit_open = True
        return self._handle

    # --- Clock, LO, Front-End Corrections, PPS, and Timebase ---

    def _apply_live_option(self, changed, reason, call):
        if self._handle:
            if changed and self._streams:
                self._run_reconfigure(reason, call)
            else:
                call()

    def set_reference_source(self, source):
        val = _parse_signal_source(source, "reference_source")
        with self._lock:
            changed = self._reference_source != val
            self._reference_source = val
            self._apply_live_option(
                changed,
                f"reference_source={val}",
                lambda: self.api.check(self.api.set_reference_source(self._handle, val), "set_reference_source"),
            )

    def get_reference_status(self):
        with self._lock:
            h = self._require_handle()
            st = _och.ReferenceStatus(struct_size=C.sizeof(_och.ReferenceStatus))
            self.api.check(self.api.get_reference_status(h, C.byref(st)), "get_reference_status")
            return _struct_to_dict(st)

    def set_rx_lo_source(self, source):
        val = _parse_signal_source(source, "rx_lo_source")
        with self._lock:
            rx_blk = self._blocks.get(_och.RX)
            if val == _och.SOURCE_EXTERNAL and rx_blk is not None:
                validate_rf_frequency(rx_blk.settings[0], val, "RX LO frequency")
            changed = self._rx_lo_source != val
            self._rx_lo_source = val
            self._apply_live_option(
                changed,
                f"rx_lo_source={val}",
                lambda: self.api.check(self.api.set_rx_lo_source(self._handle, val), "set_rx_lo_source"),
            )

    def set_tx_lo_source(self, source):
        val = _parse_signal_source(source, "tx_lo_source")
        with self._lock:
            tx_blk = self._blocks.get(_och.TX)
            if val == _och.SOURCE_EXTERNAL and tx_blk is not None:
                validate_rf_frequency(tx_blk.settings[0], val, "TX LO frequency")
            changed = self._tx_lo_source != val
            self._tx_lo_source = val
            self._apply_live_option(
                changed,
                f"tx_lo_source={val}",
                lambda: self.api.check(self.api.set_tx_lo_source(self._handle, val), "set_tx_lo_source"),
            )

    def get_lo_source(self):
        with self._lock:
            h = self._require_handle()
            cfg = _och.LoSourceConfig(struct_size=C.sizeof(_och.LoSourceConfig))
            self.api.check(self.api.get_lo_source(h, C.byref(cfg)), "get_lo_source")
            return _struct_to_dict(cfg)

    def set_rx_dc_correction(self, enabled):
        val = 1 if enabled else 0
        with self._lock:
            changed = self._rx_dc_correction is None or self._rx_dc_correction != bool(enabled)
            self._rx_dc_correction = bool(enabled)
            self._apply_live_option(
                changed,
                f"rx_dc_correction={val}",
                lambda: self.api.check(self.api.set_rx_dc_correction(self._handle, val), "set_rx_dc_correction"),
            )

    def set_rx_iq_correction(self, enabled):
        val = 1 if enabled else 0
        with self._lock:
            changed = self._rx_iq_correction is None or self._rx_iq_correction != bool(enabled)
            self._rx_iq_correction = bool(enabled)
            self._apply_live_option(
                changed,
                f"rx_iq_correction={val}",
                lambda: self.api.check(self.api.set_rx_iq_correction(self._handle, val), "set_rx_iq_correction"),
            )

    def get_rx_correction(self):
        with self._lock:
            h = self._require_handle()
            cfg = _och.RxCorrectionConfig(struct_size=C.sizeof(_och.RxCorrectionConfig))
            self.api.check(self.api.get_rx_correction(h, C.byref(cfg)), "get_rx_correction")
            return {"dc_enabled": bool(cfg.dc_enabled), "iq_enabled": bool(cfg.iq_enabled)}

    def set_pps_enabled(self, enabled):
        val = 1 if enabled else 0
        with self._lock:
            self._pps_enabled = bool(enabled)
            if self._handle:
                self.api.check(self.api.set_pps_enabled(self._handle, val), "set_pps_enabled")

    def set_time_source(self, source):
        val = _parse_time_source(source)
        with self._lock:
            self._time_source = val
            if self._handle:
                self.api.check(self.api.set_time_source(self._handle, val), "set_time_source")

    def get_time(self):
        with self._lock:
            h = self._require_handle()
            st = _och.TimeStatus(struct_size=C.sizeof(_och.TimeStatus))
            self.api.check(self.api.get_time(h, C.byref(st)), "get_time")
            return _struct_to_dict(st)

    def set_time(self, ticks, at_next_pps=False):
        with self._lock:
            h = self._require_handle()
            self.api.check(self.api.set_time(h, int(ticks), 1 if at_next_pps else 0), "set_time")

    # --- Multi-board Sync ---

    def get_sync_status(self):
        with self._lock:
            h = self._require_handle()
            st = _och.SyncStatus(struct_size=C.sizeof(_och.SyncStatus))
            self.api.check(self.api.get_sync_status(h, C.byref(st)), "get_sync_status")
            return _struct_to_dict(st)

    def set_sync(self, *, ref_out=False, trig_out=False, trig_falling=False,
                 trig_width=80, trig_period=0, loopback=False):
        with self._lock:
            h = self._require_handle()
            cfg = _och.SyncConfig()
            self.api.default_sync_config(C.byref(cfg))
            cfg.ref_out = 1 if ref_out else 0
            cfg.trig_out = 1 if trig_out else 0
            cfg.trig_falling = 1 if trig_falling else 0
            cfg.trig_width = int(trig_width)
            cfg.trig_period = int(trig_period)
            cfg.loopback = 1 if loopback else 0
            self.api.check(self.api.set_sync(h, C.byref(cfg)), "set_sync")

    def sync_trigger(self, mode=_och.SYNC_TRIGGER_NOW):
        with self._lock:
            h = self._require_handle()
            self.api.check(self.api.sync_trigger(h, int(mode)), "sync_trigger")

    def sync_clear(self):
        with self._lock:
            h = self._require_handle()
            self.api.check(self.api.sync_clear(h), "sync_clear")

    def mcs_step(self, step):
        with self._lock:
            h = self._require_handle()
            self.api.check(self.api.mcs_step(h, int(step)), "mcs_step")

    # --- Hardware Frequency Hopping (OCH >= 0.9.0) ---

    def _require_hop(self):
        if getattr(self.api, "hop_prepare", None) is None:
            raise RuntimeError(
                f"Hardware frequency hopping requires OmniCore Host >= 0.9.0 (found {self.api.version_str})"
            )

    @staticmethod
    def _build_hop_channels(items):
        count = len(items)
        arr = (_och.HopChannel * count)()
        for idx, item in enumerate(items):
            ch = arr[idx]
            if isinstance(item, _och.HopChannel):
                validate_rf_frequency(item.frequency_hz, _och.SOURCE_INTERNAL, "hop frequency_hz")
                C.memmove(C.byref(ch), C.byref(item), C.sizeof(_och.HopChannel))
                ch.struct_size = C.sizeof(_och.HopChannel)
                continue
            ch.struct_size = C.sizeof(_och.HopChannel)
            if isinstance(item, dict):
                ch.frequency_hz = validate_rf_frequency(item["frequency_hz"], _och.SOURCE_INTERNAL, "hop frequency_hz")
                ch.gain_or_atten_db = float(item.get("gain_or_atten_db", 0.0))
                raw = item.get("raw")
                if raw is not None:
                    raw_bytes = bytes(raw)
                    if len(raw_bytes) != 32:
                        raise ValueError("HopChannel raw fastlock profile must be 32 bytes")
                    ch.has_raw = 1
                    C.memmove(ch.raw, raw_bytes, 32)
            else:
                freq, gain = item
                ch.frequency_hz = validate_rf_frequency(freq, _och.SOURCE_INTERNAL, "hop frequency_hz")
                ch.gain_or_atten_db = float(gain)
        return arr

    @staticmethod
    def _build_hop_steps(items):
        count = len(items)
        arr = (_och.HopStep * count)()
        for idx, item in enumerate(items):
            step = arr[idx]
            if isinstance(item, _och.HopStep):
                C.memmove(C.byref(step), C.byref(item), C.sizeof(_och.HopStep))
                continue
            if isinstance(item, dict):
                step.rx_id = int(item.get("rx_id", _och.HOP_SKIP_ID))
                step.tx_id = int(item.get("tx_id", _och.HOP_SKIP_ID))
                step.dwell_ticks = int(item.get("dwell_ticks", 0))
                step.flags = int(item.get("flags", 0))
            else:
                rx_id = item[0]
                tx_id = item[1]
                dwell_ticks = item[2] if len(item) > 2 else 0
                flags = item[3] if len(item) > 3 else 0
                step.rx_id = int(rx_id)
                step.tx_id = int(tx_id)
                step.dwell_ticks = int(dwell_ticks)
                step.flags = int(flags)
        return arr

    def hop_prepare(self, *, rx_channels=(), tx_channels=(), steps=(),
                    dwell_us=_och.HOP_DEFAULT_DWELL_US, guard_us=_och.HOP_DEFAULT_GUARD_US,
                    flags=None, spi_div=None, readback=False):
        with self._lock:
            h = self._require_handle()
            self._require_hop()
            plan = _och.HopPlan()
            self.api.default_hop_plan(C.byref(plan))
            rx_arr = self._build_hop_channels(rx_channels) if rx_channels else None
            tx_arr = self._build_hop_channels(tx_channels) if tx_channels else None
            step_arr = self._build_hop_steps(steps) if steps else None

            if rx_arr is not None:
                plan.rx_channels = C.cast(rx_arr, C.POINTER(_och.HopChannel))
                plan.rx_channel_count = len(rx_channels)
            if tx_arr is not None:
                plan.tx_channels = C.cast(tx_arr, C.POINTER(_och.HopChannel))
                plan.tx_channel_count = len(tx_channels)
            if step_arr is not None:
                plan.steps = C.cast(step_arr, C.POINTER(_och.HopStep))
                plan.step_count = len(steps)
            if flags is not None:
                plan.flags = int(flags)
            if spi_div is not None:
                plan.spi_div = int(spi_div)

            timing = _och.HopTiming(struct_size=C.sizeof(_och.HopTiming))
            if dwell_us is not None:
                rate = self.actual_sample_rate or self.sample_rate
                self.api.check(
                    self.api.hop_plan_set_timing(C.byref(plan), int(rate), float(dwell_us), float(guard_us), C.byref(timing)),
                    "hop_plan_set_timing",
                )

            rx_out = (_och.HopChannel * len(rx_channels))() if (readback and rx_channels) else None
            tx_out = (_och.HopChannel * len(tx_channels))() if (readback and tx_channels) else None
            if rx_out is not None:
                for ch in rx_out:
                    ch.struct_size = C.sizeof(_och.HopChannel)
            if tx_out is not None:
                for ch in tx_out:
                    ch.struct_size = C.sizeof(_och.HopChannel)

            self.api.check(
                self.api.hop_prepare(h, C.byref(plan), rx_out, tx_out),
                "hop_prepare",
            )
            result = {"timing": _struct_to_dict(timing)}
            if rx_out is not None:
                result["rx_dict"] = [
                    {
                        "frequency_hz": ch.frequency_hz,
                        "gain_or_atten_db": ch.gain_or_atten_db,
                        "has_raw": bool(ch.has_raw),
                        "raw": bytes(ch.raw),
                    }
                    for ch in rx_out
                ]
            if tx_out is not None:
                result["tx_dict"] = [
                    {
                        "frequency_hz": ch.frequency_hz,
                        "gain_or_atten_db": ch.gain_or_atten_db,
                        "has_raw": bool(ch.has_raw),
                        "raw": bytes(ch.raw),
                    }
                    for ch in tx_out
                ]
            return result

    def hop_arm(self, start_ticks=0, *, flags=0, dwell_ticks=0, guard_ticks=0, spi_div=0, now=False):
        with self._lock:
            h = self._require_handle()
            self._require_hop()
            eff_flags = int(flags)
            if now:
                eff_flags |= _och.HOP_ARM_NOW
            self.api.check(
                self.api.hop_arm(h, int(start_ticks), eff_flags, int(dwell_ticks), int(guard_ticks), int(spi_div)),
                "hop_arm",
            )

    def hop_set_timing(self, dwell_us, guard_us=_och.HOP_DEFAULT_GUARD_US):
        with self._lock:
            h = self._require_handle()
            self._require_hop()
            timing = _och.HopTiming(struct_size=C.sizeof(_och.HopTiming))
            self.api.check(
                self.api.hop_set_timing(h, float(dwell_us), float(guard_us), C.byref(timing)),
                "hop_set_timing",
            )
            return _struct_to_dict(timing)

    def hop_get_timing(self):
        with self._lock:
            h = self._require_handle()
            self._require_hop()
            timing = _och.HopTiming(struct_size=C.sizeof(_och.HopTiming))
            self.api.check(self.api.hop_get_timing(h, C.byref(timing)), "hop_get_timing")
            return _struct_to_dict(timing)

    def hop_status(self):
        with self._lock:
            h = self._require_handle()
            self._require_hop()
            st = _och.HopStatus(struct_size=C.sizeof(_och.HopStatus))
            self.api.check(self.api.hop_get_status(h, C.byref(st)), "hop_get_status")
            return _struct_to_dict(st)

    def hop_stop(self):
        with self._lock:
            h = self._require_handle()
            self._require_hop()
            st = _och.HopStatus(struct_size=C.sizeof(_och.HopStatus))
            self.api.check(self.api.hop_stop(h, C.byref(st)), "hop_stop")
            return _struct_to_dict(st)

    # --- Raw SDK Command, Diagnostics & UHSIF Auto-Training (OCH >= 1.0.1) ---

    def _require_optional(self, fn_name, min_ver):
        fn = getattr(self.api, fn_name, None)
        if fn is None:
            raise RuntimeError(
                f"och_{fn_name} requires OmniCore Host >= {min_ver} (found {self.api.version_str})"
            )
        return fn

    def command(self, text, timeout_ms=5000, capacity=4096):
        """Send a raw SDK query or command (mutations require no active streams)."""
        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("command", "0.7.0")
            raw_cmd = text.encode("utf-8") if isinstance(text, str) else bytes(text)
            buf = C.create_string_buffer(max(64, int(capacity)))
            self.api.check(fn(h, raw_cmd, buf, len(buf), int(timeout_ms)), f"command({text})")
            return buf.value.decode("utf-8", errors="replace").strip()

    def get_clock(self):
        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("get_clock", "0.7.0")
            cfg = _och.ClockConfig(struct_size=C.sizeof(_och.ClockConfig))
            self.api.check(fn(h, C.byref(cfg)), "get_clock")
            return _struct_to_dict(cfg)

    def get_fir(self, direction="rx"):
        dir_val = direction if isinstance(direction, int) else (
            _och.TX if str(direction).strip().lower() == "tx" else _och.RX
        )
        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("get_fir", "0.7.0")
            cfg = _och.FirConfig(struct_size=C.sizeof(_och.FirConfig))
            self.api.check(fn(h, int(dir_val), C.byref(cfg)), "get_fir")
            d = _struct_to_dict(cfg)
            d["coefficients"] = d["coefficients"][: d["tap_count"]]
            return d

    def set_fir(self, direction, coefficients, *, factor=1, gain_db=0, enabled=False):
        """Upload and verify custom AD9361 hardware FIR coefficients (switches OCH 1.1.3+ to manual FIR policy)."""
        if isinstance(direction, int) and direction in (_och.RX, _och.TX):
            dir_val = direction
        else:
            key = str(direction).strip().lower()
            if key not in ("rx", "tx"):
                raise ValueError(f"direction must be 'rx' or 'tx', got {direction!r}")
            dir_val = _och.TX if key == "tx" else _och.RX

        taps = [int(v) for v in coefficients]
        tap_count = len(taps)
        if not (16 <= tap_count <= 128 and tap_count % 16 == 0):
            raise ValueError(f"FIR tap_count must be 16..128 in multiples of 16, got {tap_count}")
        if any(v < -32768 or v > 32767 for v in taps):
            raise ValueError("FIR coefficients must be signed 16-bit integers (-32768..32767)")
        factor_val = int(factor)
        if factor_val not in (1, 2, 4):
            raise ValueError(f"FIR factor must be 1, 2, or 4, got {factor!r}")
        if dir_val == _och.TX and factor_val == 1 and tap_count > 64:
            raise ValueError("TX FIR with factor 1 permits at most 64 taps")
        gain_val = int(gain_db)
        valid_gains = (-6, 0) if dir_val == _och.TX else (-12, -6, 0, 6)
        if gain_val not in valid_gains:
            raise ValueError(f"Unsupported {'TX' if dir_val == _och.TX else 'RX'} FIR gain_db {gain_db!r}")

        cfg = _och.FirConfig(
            struct_size=C.sizeof(_och.FirConfig),
            direction=dir_val,
            channel_mask=3,
            factor=factor_val,
            tap_count=tap_count,
            gain_db=gain_val,
            enabled=1 if enabled else 0,
        )
        for idx, val in enumerate(taps):
            cfg.coefficients[idx] = val

        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("set_fir", "0.7.0")

            def _apply():
                self.api.check(fn(h, C.byref(cfg)), "set_fir")
                self._manual_fir_loaded = True
                if enabled:
                    self._fir_off_applied = False

            self._apply_live_option(
                True,
                f"set_fir({'tx' if dir_val == _och.TX else 'rx'}, taps={tap_count}, factor={factor_val})",
                _apply,
            )

    def load_ftr(self, path_or_text, *, enable=True, coefficients_only=False):
        """Parse an ADI .ftr filter specification, stage RX/TX coefficients, and optionally enable both."""
        parsed = read_ftr(path_or_text, coefficients_only=coefficients_only)
        with self._lock:
            self._require_handle()
            for dir_key in ("rx", "tx"):
                if dir_key in parsed:
                    spec = parsed[dir_key]
                    self.set_fir(
                        dir_key,
                        spec["coefficients"],
                        factor=spec["factor"],
                        gain_db=spec["gain_db"],
                        enabled=False,
                    )
            if enable:
                if "rx" in parsed and "tx" in parsed:
                    self.set_fir_enabled(True, True)
                elif "rx" in parsed:
                    cur_tx = bool(self.get_fir("tx")["enabled"])
                    self.set_fir_enabled(True, cur_tx)
                elif "tx" in parsed:
                    cur_rx = bool(self.get_fir("rx")["enabled"])
                    self.set_fir_enabled(cur_rx, True)
        return parsed

    def set_fir_enabled(self, rx_enabled, tx_enabled):
        rx_val, tx_val = (1 if rx_enabled else 0), (1 if tx_enabled else 0)
        with self._lock:
            if not rx_val and not tx_val and self.sample_rate < MIN_NO_FIR_SAMPLE_RATE:
                raise ValueError(
                    f"Cannot disable hardware FIR while sample_rate={self.sample_rate} Hz < {MIN_NO_FIR_SAMPLE_RATE} Hz"
                )
            h = self._require_handle()
            fn = self._require_optional("set_fir_enabled", "0.7.0")

            def _apply():
                self.api.check(fn(h, rx_val, tx_val), "set_fir_enabled")
                if rx_val or tx_val:
                    self._manual_fir_loaded = True
                    self._fir_off_applied = False
                else:
                    self._fir_mode = "off"
                    self._fir_off_applied = True

            self._apply_live_option(
                True,
                f"fir_enabled=({rx_val},{tx_val})",
                _apply,
            )

    def get_rx_rssi(self):
        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("get_rx_rssi", "0.7.0")
            st = _och.RxRssi(struct_size=C.sizeof(_och.RxRssi))
            self.api.check(fn(h, C.byref(st)), "get_rx_rssi")
            return _struct_to_dict(st)

    def set_rx_rssi_enabled(self, enabled):
        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("set_rx_rssi_enabled", "0.7.0")
            self.api.check(fn(h, 1 if enabled else 0), "set_rx_rssi_enabled")

    def get_pps_status(self):
        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("get_pps_status", "0.7.0")
            st = _och.PpsStatus(struct_size=C.sizeof(_och.PpsStatus))
            self.api.check(fn(h, C.byref(st)), "get_pps_status")
            return _struct_to_dict(st)

    def get_vcxo_status(self):
        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("get_vcxo_status", "0.7.0")
            st = _och.VcxoStatus(struct_size=C.sizeof(_och.VcxoStatus))
            self.api.check(fn(h, C.byref(st)), "get_vcxo_status")
            return _struct_to_dict(st)

    def get_power_status(self, timeout_ms=200):
        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("get_power_status", "0.7.0")
            st = _och.PowerStatus(struct_size=C.sizeof(_och.PowerStatus))
            self.api.check(fn(h, C.byref(st), int(timeout_ms)), "get_power_status")
            return _struct_to_dict(st)

    def get_core_temperature(self):
        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("get_core_temperature", "0.7.0")
            st = _och.CoreTemperature(struct_size=C.sizeof(_och.CoreTemperature))
            self.api.check(fn(h, C.byref(st)), "get_core_temperature")
            return _struct_to_dict(st)

    def uhsif_get_delay(self):
        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("uhsif_get_delay", "1.0.1")
            cfg = _och.UhsifDelayConfig(struct_size=C.sizeof(_och.UhsifDelayConfig))
            self.api.check(fn(h, C.byref(cfg)), "uhsif_get_delay")
            return _struct_to_dict(cfg)

    def uhsif_reset_delay(self):
        with self._lock:
            h = self._require_handle()
            fn = self._require_optional("uhsif_reset_delay", "1.0.1")
            self.api.check(fn(h), "uhsif_reset_delay")

    def uhsif_train(self, *, per_bit=False, apply=True, keep_default_if_all_pass=True,
                    check_rx=True, blocks_per_tap=0, verify_blocks=0, rx_verify_blocks=0):
        """Run UHSIF IDELAYE2 link training and optional RX PRBS-32 check (OCH >= 1.0.1)."""
        with self._lock:
            h = self._require_handle()
            init_fn = self._require_optional("default_uhsif_train_args", "1.0.1")
            train_fn = self._require_optional("uhsif_train", "1.0.1")
            args = _och.UhsifTrainArgs()
            init_fn(C.byref(args))
            args.per_bit = 1 if per_bit else 0
            args.blocks_per_tap = int(blocks_per_tap)
            args.verify_blocks = int(verify_blocks)
            args.rx_verify_blocks = int(rx_verify_blocks)
            flags = 0
            if apply:
                flags |= _och.UHSIF_TRAIN_APPLY
            if keep_default_if_all_pass:
                flags |= _och.UHSIF_TRAIN_KEEP_DEFAULT_IF_ALL_PASS
            if check_rx:
                flags |= _och.UHSIF_TRAIN_CHECK_RX
            args.flags = flags
            res = _och.UhsifTrainResult(struct_size=C.sizeof(_och.UhsifTrainResult))
            self.api.check(train_fn(h, C.byref(args), C.byref(res)), "uhsif_train")
            return _struct_to_dict(res)


def multi_sync(devices, *, mode="chain", master_external_ref=False, mcs=True,
               loopback=False, lock_timeout_ms=15000, monitor_period=0, start_time=0):
    """Synchronize a group of OmniCore Devices (devices[0] is master)."""
    devs = [getattr(d, "device", d) for d in devices]
    if not devs:
        raise ValueError("multi_sync requires at least one Device")
    api = _och.api()
    handles = (_och.Handle * len(devs))()
    for idx, dev in enumerate(devs):
        dev.open()
        handles[idx] = dev._handle

    args = _och.MultiSyncArgs()
    api.default_multi_sync_args(C.byref(args))
    args.mode = _parse_sync_mode(mode)
    args.master_external_ref = 1 if master_external_ref else 0
    args.mcs = 1 if mcs else 0
    args.loopback = 1 if loopback else 0
    args.lock_timeout_ms = int(lock_timeout_ms)
    args.monitor_period = int(monitor_period)
    args.start_time = int(start_time)

    results = (_och.MultiSyncResult * len(devs))()
    for idx in range(len(devs)):
        results[idx].struct_size = C.sizeof(_och.MultiSyncResult)

    api.check(api.multi_sync(handles, len(devs), C.byref(args), results), "multi_sync")
    return [_struct_to_dict(results[idx]) for idx in range(len(devs))]
