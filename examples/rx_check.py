"""Receive a finite capture on RX1, RX2, or both. No RF transmission."""
import argparse
import time

import numpy as np
import pmt
from gnuradio import blocks, gr

from omnicore_gr import DEFAULT_BUFFER_ITEMS, Source


def capture(serial, mask, samples, sample_rate=4_000_000, iq_bits=12, frequency=100_000_000, fir_mode="auto"):
    graph = gr.top_block()
    source = Source(
        serial=serial, sample_rate=sample_rate, iq_bits=iq_bits,
        frequency=frequency, fir_mode=fir_mode, mask=mask, graph=graph,
    )
    sinks = []
    for ch in range(source.channels):
        head = blocks.head(gr.sizeof_gr_complex, samples)
        head.set_min_output_buffer(DEFAULT_BUFFER_ITEMS)
        sink = blocks.vector_sink_c()
        graph.connect((source, ch), head, sink)
        sinks.append(sink)
    graph.start()
    try:
        deadline = time.monotonic() + 10
        while min(sink.nitems_read(0) for sink in sinks) < samples:
            if source.last_error:
                raise RuntimeError(source.last_error)
            if time.monotonic() >= deadline:
                raise TimeoutError("No complete capture within 10 seconds")
            time.sleep(0.02)
    finally:
        graph.stop()
        graph.wait()
    if source.last_error:
        raise RuntimeError(source.last_error)
    first_ticks = []
    for index, sink in enumerate(sinks):
        data = np.asarray(sink.data(), dtype=np.complex64)
        ticks = [pmt.to_uint64(t.value) for t in sink.tags()
                 if pmt.symbol_to_string(t.key) == "omnicore_ticks"]
        if len(data) != samples or not np.all(np.isfinite(data)) or not ticks:
            raise RuntimeError("Incomplete data, invalid IQ, or missing hardware time tag")
        first_ticks.append(ticks[0])
        channel = 2 if mask == 2 else index + 1
        print(f"RX{channel}: {len(data)} samples, first hardware tick {ticks[0]}, "
              f"rate {source.actual_sample_rate} Hz, RMS {np.sqrt(np.mean(np.abs(data)**2)):.5f}")
    if len(set(first_ticks)) != 1:
        raise RuntimeError("RX channels started at different hardware times")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", default="")
    parser.add_argument("--mask", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--samples", type=int, default=65536)
    parser.add_argument("--rate", type=int, default=4_000_000)
    parser.add_argument("--iq-bits", type=int, choices=(8, 12), default=12)
    parser.add_argument("--freq", type=int, default=100_000_000)
    parser.add_argument("--fir", choices=("auto", "off"), default="auto")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("samples must be positive")
    capture(
        args.serial, args.mask, args.samples,
        sample_rate=args.rate, iq_bits=args.iq_bits, frequency=args.freq, fir_mode=args.fir,
    )
