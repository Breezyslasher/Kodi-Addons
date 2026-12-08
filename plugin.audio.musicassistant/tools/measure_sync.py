"""Measure how far the built-in speaker's real output is from the Sendspin
timeline, i.e. from where every other in-sync Music Assistant speaker is.

Reference: Kodi started with MA_SPEAKER_TAP=<file> appends each audio chunk
it receives with the local time it is due (Sendspin clock, mapped by the
speaker's own clock filter). Output: what Kodi actually plays, recorded from
the PulseAudio sink's monitor with parec, each read stamped with the same
monotonic clock. Each window of the recording is cross-correlated with the
reference; the lag is the sync error (positive = Kodi plays late).

Not included: the clock filter's own error against the server (shared by
every Sendspin client; sub-millisecond on a LAN) and anything after the
sink (a TV or receiver; that is what the "Extra delay" setting is for).
The monitor adds up to `--latency-ms` of uncertainty (its read stamps use
the earliest-arriving read, so it is usually far less).

    MA_SPEAKER_TAP=/tmp/tap.bin kodi ...        # then play music to it
    python3 tools/measure_sync.py --tap /tmp/tap.bin --device nullsink.monitor --seconds 60

Needs numpy (a test tool; not part of the add-on).
"""
import argparse
import os
import struct
import subprocess
import time

import numpy as np


def now_us():
    return time.monotonic_ns() // 1000


def capture(device, rate, seconds, latency_ms):
    """(stamps, pcm): parec reads and the monotonic time each arrived."""
    cmd = ['parec', '-d', device, '--raw', '--format=s16le', f'--rate={rate}', '--channels=2',
           f'--latency-msec={latency_ms}']
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=0)
    reads, total, end = [], bytearray(), time.monotonic() + seconds
    try:
        while time.monotonic() < end:
            data = proc.stdout.read(4 * rate // 100)        # ~10 ms
            if not data:
                break
            total += data
            reads.append((now_us(), len(total) // 4))       # time, frames so far
    finally:
        proc.terminate()
    return reads, np.frombuffer(bytes(total[:len(total) // 4 * 4]), '<i2').reshape(-1, 2)


def load_tap(path):
    chunks, data = [], open(path, 'rb').read()
    pos = 0
    while pos + 20 <= len(data):
        server_us, local_us, n = struct.unpack_from('<qqI', data, pos)
        pos += 20
        chunks.append((local_us, np.frombuffer(data[pos:pos + n], '<i2').reshape(-1, 2)))
        pos += n
    return chunks


def mono(frames):
    return frames.astype(np.float64).mean(axis=1)


def measure(reads, rec, chunks, rate, window_s=1.0, max_lag_ms=400, min_corr=0.6):
    # Recording clock: frame n was played at start + n/rate. Each read's
    # stamp is no earlier than its last frame; the smallest gap is the
    # least-delayed read, so it pins `start`.
    start = min(t - f * 1e6 / rate for t, f in reads)
    t0 = int(start)
    ref = np.zeros(len(rec) + rate * 20)
    for local_us, frames in chunks:
        i = int(round((local_us - t0) * rate / 1e6))
        if 0 <= i < len(ref) - len(frames):
            ref[i:i + len(frames)] = mono(frames)
    out = mono(rec)
    win, lag_max = int(window_s * rate), int(max_lag_ms * rate / 1000)
    results = []
    for a in range(lag_max, len(out) - win - lag_max, win):
        x = out[a:a + win]
        if np.abs(x).max() < 200:          # silence: nothing to align
            continue
        y = ref[a - lag_max:a + win + lag_max]
        # cross-correlation of x against every shift of y (FFT)
        n = 1 << int(np.ceil(np.log2(len(y) + len(x))))
        c = np.fft.irfft(np.fft.rfft(y, n) * np.conj(np.fft.rfft(x, n)), n)[:len(y) - len(x) + 1]
        energy = np.sqrt(np.convolve(y * y, np.ones(len(x)), 'valid') * (x * x).sum()) + 1e-9
        c = c / energy
        k = int(np.argmax(c))
        # Kodi late = its output at a matches the reference earlier (k < lag_max)
        results.append(((a / rate), (lag_max - k) * 1000 / rate, float(c[k])))
    return [r for r in results if r[2] >= min_corr], results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tap', required=True)
    ap.add_argument('--device', default='nullsink.monitor')
    ap.add_argument('--rate', type=int, default=48000)
    ap.add_argument('--seconds', type=float, default=60)
    ap.add_argument('--latency-ms', type=int, default=5)
    ap.add_argument('--skip-s', type=float, default=0, help='leave out the first seconds')
    a = ap.parse_args()
    if os.path.exists(a.tap):
        os.truncate(a.tap, 0)
    reads, rec = capture(a.device, a.rate, a.seconds, a.latency_ms)
    if not reads:
        raise SystemExit('nothing recorded: is PulseAudio running, and is --device right?')
    good, everything = measure(reads, rec, load_tap(a.tap), a.rate)
    good = [g for g in good if g[0] >= a.skip_s]
    print(f'{len(rec) / a.rate:.0f} s recorded, {len(everything)} windows with sound, '
          f'{len(good)} matched')
    for t, lag, c in good:
        print(f'  t={t:6.1f} s  {lag:+7.1f} ms  (match {c:.2f})')
    if good:
        lags = np.array([g[1] for g in good])
        print(f'median {np.median(lags):+.1f} ms, mean |error| {np.abs(lags).mean():.1f} ms, '
              f'95% within {np.percentile(np.abs(lags), 95):.1f} ms, '
              f'range {lags.min():+.1f} .. {lags.max():+.1f} ms, jitter (std) {lags.std():.1f} ms')


if __name__ == '__main__':
    main()
