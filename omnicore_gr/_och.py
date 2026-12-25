# SPDX-License-Identifier: GPL-3.0-or-later
"""64-bit OmniCore Host ABI 1 bindings for GNU Radio."""
import ctypes as C
import ctypes.util
import os
import re
import shutil
import sys
from functools import lru_cache
from pathlib import Path

U8, U16, I16, U32, I32, U64, I64, Size, Handle = (
    C.c_uint8, C.c_uint16, C.c_int16, C.c_uint32, C.c_int32, C.c_uint64, C.c_int64, C.c_size_t, C.c_void_p
)

ABI_VERSION = 1

# Directions and formats
RX, TX = 0, 1
PACKED12, SC16, FC32, SC8 = 0, 1, 2, 3

# Result codes
OK = 0
TIMEOUT = -1
INVALID = -2
NOT_FOUND = -3
BUSY = -4
IO = -5
UNSUPPORTED = -6
STOPPED = -7
BUFFER_SMALL = -8
PROTOCOL = -9

# RX metadata flags
START = 1
DISCONTINUITY = 2
HOST_OVERFLOW = 4
DEVICE_OVERFLOW = 8
TIME_UNKNOWN = 16
RECONFIGURED = 32
HAS_TIME = 64
END_OF_BURST = 128
LATE = 256

# TX burst flags
TX_HAS_TIME = 1
TX_START_OF_BURST = 2
TX_END_OF_BURST = 8

# Timed RX command flags
RX_TIMED = 1
RX_NOW = 2
RX_STOP = 4

# Time and signal sources
TIME_SOURCE_NONE = 0
TIME_SOURCE_EXTERNAL = 1
TIME_SOURCE_INTERNAL = 2
TIME_SOURCE_SYNC = 3

SOURCE_INTERNAL = 0
SOURCE_EXTERNAL = 1

# Device event types
EVENT_DEVICE = 1
EVENT_RX_SYNC = 2
EVENT_HOST_OVERFLOW = 3
EVENT_TRANSPORT = 4
EVENT_TX_STARVED = 5
EVENT_RECONFIGURED = 6
EVENT_TX_BURST_ACK = 7
EVENT_TX_LATE = 8
EVENT_TX_UNDERFLOW = 9
EVENT_TX_ERROR = 10
EVENT_RX_GAP = 11
EVENT_RX_LATE = 12
EVENT_TIME_INVALIDATED = 13
EVENT_SYNC_IN = 14

EVENT_NAMES = {
    EVENT_DEVICE: "device",
    EVENT_RX_SYNC: "rx_sync",
    EVENT_HOST_OVERFLOW: "host_overflow",
    EVENT_TRANSPORT: "transport",
    EVENT_TX_STARVED: "tx_starved",
    EVENT_RECONFIGURED: "reconfigured",
    EVENT_TX_BURST_ACK: "tx_burst_ack",
    EVENT_TX_LATE: "tx_late",
    EVENT_TX_UNDERFLOW: "tx_underflow",
    EVENT_TX_ERROR: "tx_error",
    EVENT_RX_GAP: "rx_gap",
    EVENT_RX_LATE: "rx_late",
    EVENT_TIME_INVALIDATED: "time_invalidated",
    EVENT_SYNC_IN: "sync_in",
}

# Multi-board sync constants
SYNC_TRIGGER_NOW = 0
SYNC_TRIGGER_AT_PPS = 1
SYNC_TRIGGER_DISARM = 2
SYNC_CHAIN = 0
SYNC_COMMON = 1

# Hardware frequency hopping constants
HOP_LOOP = 1 << 0
HOP_TRIM_GHZ = 1 << 1
HOP_BLANK_TX = 1 << 2
HOP_LOCK_MON = 1 << 3
HOP_ARM_NOW = 1 << 4
HOP_RX_EN = 1 << 5
HOP_TX_EN = 1 << 6
HOP_SKIP_ID = 0xFFF

HOP_MIN_DWELL_US = 50.0
HOP_MIN_FDD_DWELL_US = 100.0
HOP_MAX_DWELL_US = 100000.0
HOP_DEFAULT_DWELL_US = 100.0
HOP_DEFAULT_GUARD_US = 20.0
HOP_MAX_GUARD_US = 1000.0

# UHSIF IDELAYE2 automatic training constants (OCH >= 1.0.1)
UHSIF_DATA_LANES = 32
UHSIF_CTRL_LANES = 6
UHSIF_TOTAL_LANES = 38
UHSIF_TAP_COUNT = 32
UHSIF_DEFAULT_TAP = 24
UHSIF_TRAIN_APPLY = 1 << 0
UHSIF_TRAIN_KEEP_DEFAULT_IF_ALL_PASS = 1 << 1
UHSIF_TRAIN_CHECK_RX = 1 << 2


class DeviceInfo(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("abi_version", U32),
        ("serial", C.c_char * 128), ("name", C.c_char * 128),
        ("driver", C.c_char * 32), ("firmware", C.c_char * 128),
        ("usb_speed_mbps", U32), ("rx_channels", U32), ("tx_channels", U32),
        ("hardware_timestamps", U32), ("max_sample_rate", U32),
    ]


class Config(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("sample_rate", U32), ("rx_mask", U32), ("tx_mask", U32),
        ("rx_frequency", U64), ("tx_frequency", U64),
        ("rx_bandwidth", U32), ("tx_bandwidth", U32),
        ("rx_gain", C.c_double * 2), ("tx_attenuation", C.c_double * 2),
        ("rx_agc", U32), ("usb_iq_bits", U32), ("usb_framing", U32), ("reserved", U32 * 5),
    ]


class StreamArgs(C.Structure):
    _fields_ = [(name, U32) for name in (
        "struct_size", "direction", "format", "transfer_bytes", "usb_queue_depth",
        "host_buffer_bytes", "start_flags", "num_samples", "start_time_lo", "start_time_hi",
    )] + [("reserved", U32 * 6)]


class Metadata(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("flags", U32), ("epoch", U64), ("sample_index", U64),
        ("host_dropped_samples", U64), ("device_dropped_samples", I64),
        ("host_monotonic_ns", U64), ("time_ticks", U64), ("tick_rate", U32), ("reserved", U32),
    ]


class TxMetadata(C.Structure):
    _fields_ = [("struct_size", U32), ("flags", U32), ("time_ticks", U64)]


class TimeStatus(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("capable", U32), ("valid", U32), ("armed", U32),
        ("source", U32), ("ref_present", U32), ("pps_count", U32), ("tick_rate", U32),
        ("now", U64), ("last_pps", U64),
        ("framing", U32), ("rx_timed", U32), ("fpga_version", U32), ("reserved", U32 * 5),
    ]


class Stats(C.Structure):
    _fields_ = [("struct_size", U32), ("running", U32)] + [(name, U64) for name in (
        "usb_bytes", "samples", "host_dropped_samples", "headers", "resyncs", "host_queue_bytes",
        "host_queue_peak_bytes", "usb_queue_pending", "transfer_errors", "device_overflows",
        "device_underflows", "event_drops", "tx_starvation_events", "elapsed_ns", "tx_padding_samples",
    )]


class Event(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("type", U32),
        ("sequence", U64), ("host_monotonic_ns", U64), ("epoch", U64),
        ("message", C.c_char * 512),
        ("hw_time", U64), ("code", U32), ("block", U32),
        ("count", U32), ("reserved_event", U32),
    ]


class RxCorrectionConfig(C.Structure):
    _fields_ = [("struct_size", U32), ("dc_enabled", U32), ("iq_enabled", U32), ("reserved", U32 * 5)]


class LoSourceConfig(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("rx_source", U32), ("tx_source", U32), ("reserved0", U32),
        ("rx_frequency", U64), ("tx_frequency", U64), ("reserved", U32 * 8),
    ]


class ReferenceStatus(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("source", U32), ("initialized", U32),
        ("gpio_verified", U32), ("chip_verified", U32),
        ("lock_known", U32), ("locked", I32),
        ("led_known", U32), ("led_on", I32),
        ("led_mode", U32), ("reference_hz", U32), ("oscillator_hz", U32),
        ("r_counter", U32), ("n_counter", U32),
        ("source_known", U32), ("last_error", I32), ("reserved", U32 * 8),
    ]


class SyncStatus(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("capable", U32), ("ref40_present", U32), ("ref40_hz", U32),
        ("ref_out", U32), ("trig_out", U32), ("trig_falling", U32), ("trig_width", U32),
        ("trig_period", U32), ("armed", U32), ("loopback", U32), ("time_pps_sync", U32),
        ("sync_count", U32), ("sync_interval", U32), ("pps_count", U32), ("pps_interval", U32),
        ("trig_count", U32), ("mcs_step", I32), ("mcs_done", U32), ("version", U32),
        ("reserved", U32 * 6),
    ]


class SyncConfig(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("ref_out", U32), ("trig_out", U32), ("trig_falling", U32),
        ("trig_width", U32), ("trig_period", U32), ("loopback", U32), ("reserved", U32 * 5),
    ]


class MultiSyncArgs(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("mode", U32), ("master_external_ref", U32), ("mcs", U32),
        ("loopback", U32), ("lock_timeout_ms", U32), ("monitor_period", U32), ("reserved0", U32),
        ("start_time", U64), ("reserved", U32 * 6),
    ]


class MultiSyncResult(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("locked", U32), ("edges", U32), ("interval", U32),
        ("interval_error", I32), ("mcs_done", U32), ("time_valid", U32), ("tick_rate", U32),
        ("time_at_sync", U64), ("reserved", U32 * 6),
    ]


class HopTiming(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("sample_rate_hz", U32),
        ("dwell_us", C.c_double), ("guard_us", C.c_double),
        ("dwell_ticks", U32), ("guard_ticks", U32), ("active_ticks", U32), ("running", U32),
        ("actual_dwell_us", C.c_double), ("actual_guard_us", C.c_double),
        ("active_us", C.c_double), ("hops_per_second", C.c_double),
        ("effective_time_ticks", U64), ("effective_hop_index", U64),
        ("reserved", U32 * 4),
    ]


class HopChannel(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("frequency_hz", U64), ("gain_or_atten_db", C.c_double),
        ("has_raw", U32), ("raw", U8 * 32), ("reserved", U32 * 4),
    ]


class HopStep(C.Structure):
    _fields_ = [("rx_id", U16), ("tx_id", U16), ("dwell_ticks", U32), ("flags", U8), ("pad", U8 * 3)]


class HopPlan(C.Structure):
    _fields_ = [
        ("struct_size", U32),
        ("rx_channels", C.POINTER(HopChannel)), ("rx_channel_count", Size),
        ("tx_channels", C.POINTER(HopChannel)), ("tx_channel_count", Size),
        ("steps", C.POINTER(HopStep)), ("step_count", Size),
        ("default_dwell_ticks", U32), ("guard_ticks", U32), ("flags", U32), ("spi_div", U32),
        ("reserved", U32 * 4),
    ]


class HopStatus(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("capable", U32), ("armed", U32), ("running", U32),
        ("preload_ready", U32), ("spi_busy", U32), ("spi_owned_pl", U32), ("time_valid", U32),
        ("rx_lock", U32), ("tx_lock", U32), ("active_slot", U32), ("preload_state", U32),
        ("seq_ptr", U32), ("spi_div", U32),
        ("completed_hops", U64),
        ("spi_underruns", U32), ("radio_underruns", U32), ("rx_unlocks", U32), ("tx_unlocks", U32),
        ("max_rx_lock_10ns", U32), ("max_tx_lock_10ns", U32),
        ("last_rx_lock_10ns", U32), ("last_tx_lock_10ns", U32),
        ("reserved", U32 * 4),
    ]


class FirConfig(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("direction", U32), ("channel_mask", U32),
        ("factor", U32), ("tap_count", U32), ("gain_db", I32),
        ("enabled", U32), ("verified", U32), ("crc32", U32),
        ("coefficients", I16 * 128), ("reserved", U32 * 7),
    ]


class ClockConfig(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("reference_hz", U32),
        ("rx_hz", U32 * 6), ("tx_hz", U32 * 6), ("reserved", U32 * 8),
    ]


class PpsStatus(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("available", U32), ("enabled", U32), ("state", U32),
        ("signal_present", U32), ("frequency_valid", U32),
        ("nominal_hz", U32), ("measured_hz", U32), ("pulse_count", U32),
        ("invalid_count", U32), ("age_ms", U32),
        ("raw_counter", U32), ("hardware_timeout", U32), ("lock_known", U32),
        ("error_ppm", C.c_double), ("locked", I32), ("reserved", U32 * 7),
    ]


class VcxoStatus(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("requested_mode", U32), ("applied_mode", U32), ("pending", U32),
        ("error", I32),
        ("pll_enabled", U32), ("bridge_alive", U32), ("ack_age_ms", U32),
        ("pa4_driving", I32), ("dac_code", I32),
        ("state", U32), ("samples", U32), ("request_id", U32), ("locked", I32),
        ("k_ppb_per_lsb", C.c_double), ("error_ppb", C.c_double), ("phase_ns", C.c_double),
        ("reserved", U32 * 8),
    ]


class PowerStatus(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("log_endpoint_present", U32),
        ("snapshot_valid", U32), ("conflicting_snapshots", U32),
        ("attached_state", U32), ("current_detected", U32),
        ("source_current_ma", I32), ("supports_3a", I32),
        ("raw_08", U32), ("raw_09", U32), ("raw_0a", U32), ("live", U32),
        ("reserved", U32 * 4),
    ]


class CoreTemperature(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("valid", U32), ("milli_celsius", I32),
        ("age_ms", U32), ("overtemperature", U32), ("reserved", U32 * 3),
    ]


class RxRssi(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("enabled", U32), ("usb_rx_mask", U32), ("valid", U32 * 2),
        ("rssi_db", C.c_double * 2), ("reserved", U32 * 4),
    ]


class UhsifDelayConfig(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("capable", U32), ("default_tap", U32),
        ("per_bit", U32), ("global_tap", U32),
        ("lane_taps", U8 * 38), ("pad", U8 * 2), ("reserved", U32 * 4),
    ]


class UhsifTrainArgs(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("per_bit", U32), ("blocks_per_tap", U32),
        ("verify_blocks", U32), ("rx_verify_blocks", U32), ("flags", U32),
        ("reserved", U32 * 6),
    ]


class UhsifTrainResult(C.Structure):
    _fields_ = [
        ("struct_size", U32), ("per_bit", U32), ("applied", U32),
        ("verified", U32), ("kept_default", U32), ("global_pass_mask", U32),
        ("global_min_tap", I32), ("global_max_tap", I32), ("global_selected_tap", I32),
        ("bit_pass_mask", U32 * 32), ("bit_min_tap", I32 * 32), ("bit_max_tap", I32 * 32),
        ("applied_taps", U8 * 38), ("pad", U8 * 2),
        ("verify_blocks", U32), ("verify_hdr_errors", U32),
        ("verify_word_errors", U32), ("verify_err_mask", U32),
        ("rx_checked", U32), ("rx_passed", U32), ("rx_blocks", U32),
        ("rx_hdr_errors", U32), ("rx_seq_errors", U32),
        ("rx_word_errors", U32), ("rx_err_mask", U32),
        ("elapsed_ms", U32), ("reserved", U32 * 6),
    ]


def parse_version(text):
    """Parse an OCH semantic version string (e.g. '1.0.2') into a 3-tuple of ints."""
    match = re.match(r"^\s*(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$", str(text))
    if not match:
        raise ValueError(f"Unrecognized OmniCore Host version string: {text!r}")
    return tuple(int(part) for part in match.groups())


def _opt_omnicore_candidates(libname, opt_root=Path("/opt/omnicore")):
    if not opt_root.is_dir():
        return []
    versions = []
    for entry in opt_root.iterdir():
        if not entry.is_dir():
            continue
        candidate = entry / "lib" / libname
        if candidate.is_file():
            try:
                key = parse_version(entry.name)
            except ValueError:
                key = (0, 0, 0)
            versions.append((key, candidate))
    versions.sort(key=lambda item: item[0], reverse=True)
    return [candidate for _, candidate in versions]


def library_path(platform=None, env=None, which=None):
    env = os.environ if env is None else env
    which = shutil.which if which is None else which
    plat = sys.platform if platform is None else platform

    explicit = env.get("OMNICORE_LIBRARY")
    if explicit:
        return str(Path(explicit).expanduser().resolve(strict=True))

    if plat.startswith("win") or (platform is None and os.name == "nt"):
        cli = which("och.exe") or which("och")
        folders = [Path(env.get("ProgramFiles", "C:/Program Files")) / "OmniCore Host/bin"]
        if cli:
            folders.insert(0, Path(cli).resolve().parent)
        for folder in folders:
            candidate = folder / "omnicore.dll"
            if candidate.is_file():
                return str(candidate)
        return "omnicore.dll"

    libname = "libomnicore.1.dylib" if plat == "darwin" else "libomnicore.so.1"
    candidates = []
    cli = which("och")
    if cli:
        resolved = Path(cli).resolve()
        candidates.append(resolved.parent.parent / "lib" / libname)
        candidates.append(resolved.parent / libname)
    candidates.extend(_opt_omnicore_candidates(libname))
    if plat == "darwin":
        candidates.append(Path("/opt/homebrew/lib") / libname)
    candidates.append(Path("/usr/local/lib") / libname)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return C.util.find_library("omnicore") or libname


class API:
    def __init__(self):
        path = library_path()
        self._dll_dir = None
        if os.name == "nt" and os.path.isabs(path) and hasattr(os, "add_dll_directory"):
            parent = Path(path).parent
            if parent.is_dir():
                self._dll_dir = os.add_dll_directory(str(parent))
        try:
            self.lib = C.CDLL(path)
        except OSError as exc:
            raise RuntimeError(
                f"Cannot load {path}. Install OmniCore Host (>= 0.7.0, e.g. 1.1.1) or set OMNICORE_LIBRARY. {exc}"
            ) from exc

        ptr = C.POINTER
        required_specs = {
            "version": (C.c_char_p, []),
            "last_error": (C.c_char_p, []),
            "default_config": (None, [ptr(Config)]),
            "default_stream_args": (None, [ptr(StreamArgs), C.c_int]),
            "list": (C.c_int, [ptr(DeviceInfo), Size, ptr(Size)]),
            "open": (C.c_int, [C.c_char_p, ptr(Handle)]),
            "close": (C.c_int, [Handle]),
            "get_info": (C.c_int, [Handle, ptr(DeviceInfo)]),
            "configure": (C.c_int, [Handle, ptr(Config)]),
            "get_config": (C.c_int, [Handle, ptr(Config)]),
            "poll_event": (C.c_int, [Handle, ptr(Event), U32]),
            "create_stream": (C.c_int, [Handle, ptr(StreamArgs), ptr(Handle)]),
            "destroy_stream": (C.c_int, [Handle]),
            "start": (C.c_int, [Handle]),
            "stop": (C.c_int, [Handle, U32]),
            "flush": (C.c_int, [Handle, U32]),
            "get_stats": (C.c_int, [Handle, ptr(Stats)]),
            "recv": (C.c_int, [Handle, Handle, Size, ptr(Size), ptr(Metadata), U32]),
            "send": (C.c_int, [Handle, Handle, Size, ptr(Size), U32]),
            "send_burst": (C.c_int, [Handle, Handle, Size, ptr(TxMetadata), ptr(Size), U32]),
            "rx_command": (C.c_int, [Handle, U32, U64, U32]),
            "get_time": (C.c_int, [Handle, ptr(TimeStatus)]),
            "set_time": (C.c_int, [Handle, U64, U32]),
            "set_time_source": (C.c_int, [Handle, U32]),
            "get_rx_correction": (C.c_int, [Handle, ptr(RxCorrectionConfig)]),
            "set_rx_dc_correction": (C.c_int, [Handle, U32]),
            "set_rx_iq_correction": (C.c_int, [Handle, U32]),
            "get_lo_source": (C.c_int, [Handle, ptr(LoSourceConfig)]),
            "set_rx_lo_source": (C.c_int, [Handle, U32]),
            "set_tx_lo_source": (C.c_int, [Handle, U32]),
            "get_reference_status": (C.c_int, [Handle, ptr(ReferenceStatus)]),
            "set_reference_source": (C.c_int, [Handle, U32]),
            "set_pps_enabled": (C.c_int, [Handle, U32]),
            "default_sync_config": (None, [ptr(SyncConfig)]),
            "get_sync_status": (C.c_int, [Handle, ptr(SyncStatus)]),
            "set_sync": (C.c_int, [Handle, ptr(SyncConfig)]),
            "sync_trigger": (C.c_int, [Handle, U32]),
            "sync_clear": (C.c_int, [Handle]),
            "mcs_step": (C.c_int, [Handle, U32]),
            "default_multi_sync_args": (None, [ptr(MultiSyncArgs)]),
            "multi_sync": (C.c_int, [ptr(Handle), Size, ptr(MultiSyncArgs), ptr(MultiSyncResult)]),
        }
        for name, (result, arguments) in required_specs.items():
            fn = getattr(self.lib, "och_" + name)
            fn.restype, fn.argtypes = result, arguments
            setattr(self, name, fn)

        optional_specs = {
            "command": (C.c_int, [Handle, C.c_char_p, C.c_char_p, Size, U32]),
            "get_fir": (C.c_int, [Handle, C.c_int, ptr(FirConfig)]),
            "set_fir": (C.c_int, [Handle, ptr(FirConfig)]),
            "set_fir_enabled": (C.c_int, [Handle, U32, U32]),
            "get_clock": (C.c_int, [Handle, ptr(ClockConfig)]),
            "set_clock": (C.c_int, [Handle, ptr(ClockConfig)]),
            "set_sample_rate": (C.c_int, [Handle, U32]),
            "get_pps_status": (C.c_int, [Handle, ptr(PpsStatus)]),
            "get_vcxo_status": (C.c_int, [Handle, ptr(VcxoStatus)]),
            "get_power_status": (C.c_int, [Handle, ptr(PowerStatus), U32]),
            "get_core_temperature": (C.c_int, [Handle, ptr(CoreTemperature)]),
            "get_rx_rssi": (C.c_int, [Handle, ptr(RxRssi)]),
            "set_rx_rssi_enabled": (C.c_int, [Handle, U32]),
            "default_hop_plan": (None, [ptr(HopPlan)]),
            "hop_prepare": (C.c_int, [Handle, ptr(HopPlan), ptr(HopChannel), ptr(HopChannel)]),
            "hop_arm": (C.c_int, [Handle, U64, U32, U32, U32, U32]),
            "hop_stop": (C.c_int, [Handle, ptr(HopStatus)]),
            "hop_get_status": (C.c_int, [Handle, ptr(HopStatus)]),
            "hop_plan_set_timing": (C.c_int, [ptr(HopPlan), U32, C.c_double, C.c_double, ptr(HopTiming)]),
            "hop_set_timing": (C.c_int, [Handle, C.c_double, C.c_double, ptr(HopTiming)]),
            "hop_get_timing": (C.c_int, [Handle, ptr(HopTiming)]),
            "default_uhsif_train_args": (None, [ptr(UhsifTrainArgs)]),
            "uhsif_get_delay": (C.c_int, [Handle, ptr(UhsifDelayConfig)]),
            "uhsif_set_delay": (C.c_int, [Handle, ptr(UhsifDelayConfig)]),
            "uhsif_reset_delay": (C.c_int, [Handle]),
            "uhsif_train": (C.c_int, [Handle, ptr(UhsifTrainArgs), ptr(UhsifTrainResult)]),
        }
        for name, (result, arguments) in optional_specs.items():
            fn = getattr(self.lib, "och_" + name, None)
            if fn is not None:
                fn.restype, fn.argtypes = result, arguments
            setattr(self, name, fn)

        self.version_str = self.version().decode(errors="replace")
        try:
            self.version_tuple = parse_version(self.version_str)
        except ValueError as exc:
            raise RuntimeError(f"Expected 64-bit OmniCore Host >= 0.7.0 (ABI 1), found {self.version_str}") from exc
        if C.sizeof(Handle) != 8 or self.version_tuple < (0, 7, 0):
            raise RuntimeError(f"Expected 64-bit OmniCore Host >= 0.7.0 (ABI 1), found {self.version_str}")

    def check(self, rc, operation):
        if rc:
            detail = (self.last_error() or b"").decode(errors="replace")
            raise RuntimeError(f"OCH {operation} failed ({rc}): {detail}")


@lru_cache(maxsize=1)
def api():
    return API()
