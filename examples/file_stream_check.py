"""Linux USB RX-to-disk benchmark with optional TX replay. Raw files are temporary."""
import argparse
import gc
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

import numpy as np
from gnuradio import blocks, gr

from omnicore_gr import DEFAULT_BUFFER_ITEMS, Sink, Source, _och


class CaptureSource(Source):
    def __init__(self, count, **kwargs):
        super().__init__(**kwargs)
        self.count = count
        self.first_time = self.first_tick = None
        self.gaps = self.missing = 0
        self.valid_ticks = True

    def _tag_boundary(self, md):
        super()._tag_boundary(md)
        offset = self.nitems_written(0)
        if offset >= self.count:
            return
        if self.first_time is None:
            self.first_time, self.first_tick = time.monotonic(), md.time_ticks
        self.gaps += int(bool(md.flags & _och.DISCONTINUITY))
        missing = md.time_ticks - self.first_tick - offset
        self.valid_ticks &= bool(md.flags & _och.HAS_TIME) and missing >= self.missing
        self.missing = missing


def receive(args, paths, count, radio):
    graph = gr.top_block()
    source = CaptureSource(count, graph=graph, **radio)
    scalar = args.format == "f32"
    width = gr.sizeof_float if scalar else gr.sizeof_gr_complex
    writers = []
    for ch, path in enumerate(paths):
        head = blocks.head(gr.sizeof_gr_complex, count)
        head.set_min_output_buffer(DEFAULT_BUFFER_ITEMS)
        chain = [(source, ch), head]
        if scalar:
            real = blocks.complex_to_real(1)
            real.set_min_output_buffer(DEFAULT_BUFFER_ITEMS)
            chain.append(real)
        writer = blocks.file_sink(width, str(path), False)
        graph.connect(*chain, writer)
        writers.append(writer)
    graph.run()
    ended = time.monotonic()
    if source.last_error or source.first_time is None:
        raise RuntimeError(source.last_error or "No RX samples")
    counts = [w.nitems_read(0) for w in writers]
    for w in writers:
        w.close()
        w.do_update()
    graph.disconnect_all()
    sizes = [p.stat().st_size for p in paths]
    if counts != [count] * 2 or sizes != [width * count] * 2:
        raise RuntimeError(f"Incomplete RX files: samples={counts}, bytes={sizes}")
    for path in paths:
        with path.open("r+b") as f:
            os.fsync(f.fileno())
    synced = time.monotonic()
    for path in paths:
        with path.open("rb") as f:
            for offset in (0, count // 2, count - 256):
                f.seek(offset * width)
                data = np.fromfile(f, dtype="<f4" if scalar else "<c8", count=256)
                if len(data) != 256 or not np.isfinite(data).all() or not np.any(data):
                    raise RuntimeError(f"Invalid RX data in {path.name} at sample {offset}")
    stats = source.last_stats
    return dict(rate=source.actual_sample_rate, samples=counts, bytes=sizes, gaps=source.gaps,
                missing_per_channel=source.missing, valid_ticks=source.valid_ticks,
                host_dropped=stats["host_dropped_samples"], device_overflows=stats["device_overflows"],
                usb_errors=stats["transfer_errors"], seconds_to_stop=ended-source.first_time,
                seconds_to_fsync=synced-source.first_time,
                MBps_to_fsync=sum(sizes)/1e6/(synced-source.first_time))


class ReplaySink(Sink):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.snapshots = []

    def _report_changes(self, stats):
        super()._report_changes(stats)
        self.snapshots.append((stats["samples"], stats["device_underflows"], stats["tx_starvation_events"]))


def replay(args, paths, count, radio):
    graph = gr.top_block()
    sink = ReplaySink(graph=graph, attenuation1=89.75, attenuation2=89.75, **radio)
    scalar = args.format == "f32"
    for ch, path in enumerate(paths):
        reader = blocks.file_source(gr.sizeof_float if scalar else gr.sizeof_gr_complex, str(path), False)
        reader.set_min_output_buffer(DEFAULT_BUFFER_ITEMS)
        chain = [reader]
        if scalar:
            convert = blocks.float_to_complex(1)  # I=input, Q=0
            convert.set_min_output_buffer(DEFAULT_BUFFER_ITEMS)
            chain.append(convert)
        graph.connect(*chain, (sink, ch))
    begin = time.monotonic()
    graph.run()
    elapsed = time.monotonic() - begin
    if sink.last_error:
        raise RuntimeError(sink.last_error)
    counts = [sink.nitems_read(ch) for ch in range(2)]
    if counts != [count] * 2:
        raise RuntimeError(f"TX consumed {counts}, expected {count} samples/channel")
    stats = sink.last_stats
    return dict(rate=sink.actual_sample_rate, samples=counts, elapsed_s=elapsed,
                och_samples=stats["samples"], device_underflows=stats["device_underflows"],
                host_starvations=stats["tx_starvation_events"], usb_errors=stats["transfer_errors"],
                padding=stats["tx_padding_samples"], counter_snapshots=sink.snapshots)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="existing directory on the target disk")
    parser.add_argument("--format", choices=["cf32", "f32"], default="cf32")
    parser.add_argument("--tx", action="store_true", help="also replay both capture files through TX1 and TX2")
    parser.add_argument("--seconds", type=int, default=10)
    parser.add_argument("--serial", default="")
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("seconds must be positive")
    rate = 61_440_000
    count = rate * args.seconds
    space = count * 2 * (8 if args.format == "cf32" else 4)
    if shutil.disk_usage(args.directory).free < space + 10 * 2**30:
        parser.error("insufficient space for the bounded recording plus 10 GiB reserve")
    radio = dict(serial=args.serial, mask=3, sample_rate=rate, frequency=1_000_000_000, bandwidth=50_000_000)
    with tempfile.TemporaryDirectory(prefix="omnicore-iq-", dir=args.directory) as tmp:
        paths = [Path(tmp) / f"rx{ch}.{args.format}" for ch in (1, 2)]
        print(json.dumps({"format": args.format, "rx": receive(args, paths, count, radio)}), flush=True)
        gc.collect()
        if args.tx:
            print(json.dumps({"format": args.format, "tx": replay(args, paths, count, radio)}), flush=True)
    print("Temporary data deleted.", flush=True)


if __name__ == "__main__":
    main()
