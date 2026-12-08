"""Turn timestamped Sendspin audio into a live WAV stream Kodi plays.

Music Assistant sends PCM chunks stamped with the server time they must be
heard. Kodi can only play a URL, so this module runs a tiny HTTP server on
127.0.0.1 and serves one endless WAV per playback session:

    chunks --> ChunkStore (by server time) --release clock--> WAV bytes --> Kodi

Output position k (in frames) of a session should be heard at local time
    P(k) = P0 + delta + k / rate
P0 is the session's start time (now + lead when it starts), delta the
correction auto-sync measures from Kodi's real play position. Bytes are
released `lead` seconds before they are due, which is the audio Kodi buffers
before it starts. The time filter maps P(k) to server time to pick content;
small clock drift is corrected by dropping or repeating a single frame (at
most one per 100 ms: inaudible, far under Sendspin's 0.5 % speed limit),
large jumps are resynchronised at once.

Kodi opens the URL more than once (probe, tag reader, player). Every reader
starts at the beginning of the session, so Kodi's reported play time is the
session position, which is what auto-sync needs.
"""
import bisect
import logging
import struct
import threading
from array import array
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import audioop  # removed in Python 3.13; fast path where present
except ImportError:  # pragma: no cover
    audioop = None

from .websocket import now_us

log = logging.getLogger(__name__)

RATE = 48000                    # default; 44100 is the other choice (setting)
RATES = (48000, 44100)
CHANNELS = 2
FRAME = CHANNELS * 2            # bytes per frame (16-bit stereo)
TICK = 0.02                     # release every 20 ms
KEEP_FROM_START_US = 15_000_000  # keep the session start for late readers
TRIM_TO_US = 5_000_000
SKIP_SILENCE_US = 2_000_000     # what a Prev/Next playlist item plays


def frames_to_us(frames, rate=RATE):
    return frames * 1_000_000 // rate


def us_to_frames(us, rate=RATE):
    return int(round(us * rate / 1_000_000))


def wav_header(data_size=None, rate=RATE):
    """WAV header; without a size it describes an endless stream."""
    riff = 0xFFFFFFFF if data_size is None else 36 + data_size
    if data_size is None:
        data_size = 0xFFFFFFFF - 36
    return (b'RIFF' + struct.pack('<I', riff) + b'WAVE' +
            b'fmt ' + struct.pack('<IHHIIHH', 16, 1, CHANNELS, rate, rate * FRAME, FRAME, 16) +
            b'data' + struct.pack('<I', data_size))


def apply_gain(pcm, gain):
    if gain >= 0.999:
        return pcm
    if gain <= 0.0:
        return bytes(len(pcm))
    if audioop is not None:
        return audioop.mul(pcm, 2, gain)
    a = array('h')
    a.frombytes(pcm)
    g = int(gain * 32768)
    a = array('h', [(x * g) >> 15 for x in a])
    return a.tobytes()


def volume_gain(volume, muted):
    """Sendspin volume (perceived loudness 0-100) -> linear gain (spec)."""
    return 0.0 if muted else (max(0, min(100, volume)) / 100.0) ** 1.5


class ChunkStore:
    """Audio chunks ordered by server timestamp, read back by time."""

    def __init__(self, rate=RATE):
        self.rate = rate
        self._ts = []       # chunk start times (server µs)
        self._data = []     # pcm bytes
        self._lock = threading.Lock()
        self.late_frames = 0

    def add(self, server_us, pcm):
        with self._lock:
            i = bisect.bisect_right(self._ts, server_us)
            self._ts.insert(i, server_us)
            self._data.insert(i, pcm)

    def clear(self, from_server_us=None):
        with self._lock:
            if from_server_us is None:
                self._ts, self._data = [], []
            else:
                i = bisect.bisect_left(self._ts, from_server_us)
                del self._ts[i:], self._data[i:]

    def buffered_until(self):
        with self._lock:
            if not self._ts:
                return None
            return self._ts[-1] + frames_to_us(len(self._data[-1]) // FRAME, self.rate)

    def __len__(self):
        return len(self._ts)

    def read(self, start_us, frames):
        """PCM for [start_us, start_us + frames); silence where none.

        Returns (pcm, frames_with_audio). Chunks wholly before start_us are
        dropped (late audio).
        """
        out = bytearray(frames * FRAME)
        filled = 0
        end_us = start_us + frames_to_us(frames, self.rate)
        with self._lock:
            # drop chunks that end before the read window
            while self._ts:
                c_end = self._ts[0] + frames_to_us(len(self._data[0]) // FRAME, self.rate)
                if c_end > start_us:
                    break
                self._ts.pop(0)
                self._data.pop(0)
            for ts, data in zip(self._ts, self._data):
                if ts >= end_us:
                    break
                n = len(data) // FRAME
                off = us_to_frames(ts - start_us, self.rate)   # chunk start in window
                src = max(0, -off)
                dst = max(0, off)
                count = min(n - src, frames - dst)
                if count <= 0:
                    continue
                out[dst * FRAME:(dst + count) * FRAME] = data[src * FRAME:(src + count) * FRAME]
                filled += count
        return bytes(out), min(filled, frames)


class Session:
    def __init__(self, number, p0_us, rate=RATE):
        self.number = number
        self.rate = rate
        self.p0 = p0_us
        self.delta = 0                 # auto-sync correction (µs)
        self.released = 0              # frames released
        self.content_base = None       # server time content is counted from
        self.content_frames = 0        # frames of content read since content_base
        self.buf = bytearray()         # released bytes kept for readers
        self.buf_start = 0             # frame index of buf[0]
        self.ended = False
        self.skipped = False           # a Prev/Next was sent for this session
        self.readers = 0
        self.last_fix = 0
        self.reader_start = 0          # frame the latest reader started at
        self.silence_frames = 0
        self.corrections = 0

    def local_due(self, frame):
        return self.p0 + self.delta + frames_to_us(frame, self.rate)

    @property
    def content_us(self):
        """Server time of the next content frame (exact, no rounding drift)."""
        return self.content_base + frames_to_us(self.content_frames, self.rate)

    def resync_content(self, server_us):
        self.content_base, self.content_frames = server_us, 0


class AudioPipeline:
    """Owns the chunk store, the release clock and the local HTTP server."""

    def __init__(self, clock, lead_ms=3000, port=0, rate=RATE):
        self.clock = clock               # TimeFilter
        self.lead_us = lead_ms * 1000
        self.rate = rate if rate in RATES else RATE
        self.store = ChunkStore(self.rate)
        self.volume = 100
        self.muted = False
        self.output_delay_us = 0         # extra delay after Kodi (TV, AVR)
        self._gain = 1.0
        self._session = None
        self._numbers = 0
        self._cond = threading.Condition()
        self._stop = threading.Event()
        self._server = ThreadingHTTPServer(('127.0.0.1', port), _make_handler(self))
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._threads = [
            threading.Thread(target=self._server.serve_forever, name='sendspin-http', daemon=True),
            threading.Thread(target=self._release_loop, name='sendspin-release', daemon=True),
        ]
        for t in self._threads:
            t.start()
        self.on_skip = None      # callback(direction) for Kodi Previous/Next

    # ---------------------------------------------------------- public API
    def url(self, session=None):
        s = session or self._session
        return f'http://127.0.0.1:{self.port}/stream/{s.number if s else 0}.wav'

    def skip_url(self, direction, session=None):
        """Playlist neighbour of the stream: opening it means Kodi Prev/Next.

        Kodi also opens the next item by itself when a stream reaches its
        end (even while paused), so a skip only counts while its session
        is still live, and only once.
        """
        s = session or self._session
        return f'http://127.0.0.1:{self.port}/skip/{s.number if s else 0}/{direction}.wav'

    def start_session(self, delta_us=0):
        """Begin a new playback session (new URL); ends the previous one.

        delta_us: expected extra delay before Kodi starts playing it.
        """
        with self._cond:
            if self._session:
                self._session.ended = True
            self._numbers += 1
            self._session = Session(self._numbers, now_us() + self.lead_us, self.rate)
            self._session.delta = int(delta_us)
            self._cond.notify_all()
            log.info('stream: session %d started', self._numbers)
            return self.url()

    def end_session(self):
        """End the current session: readers get EOF, so Kodi stops."""
        with self._cond:
            if self._session:
                self._session.ended = True
                log.info('stream: session %d ended (silence %d frames, %d corrections)',
                         self._session.number, self._session.silence_frames,
                         self._session.corrections)
            self._session = None
            self._cond.notify_all()

    @property
    def active(self):
        return self._session is not None

    @property
    def session_age_s(self):
        s = self._session
        return (now_us() - s.p0 + self.lead_us) / 1e6 if s else 0.0

    @property
    def session_delta_us(self):
        s = self._session
        return s.delta if s else 0

    @property
    def readers(self):
        s = self._session
        return s.readers if s else 0

    def add_audio(self, server_us, pcm):
        self.store.add(server_us, pcm)

    def clear(self, from_server_us=None):
        self.store.clear(from_server_us)

    def set_volume(self, volume, muted):
        self.volume, self.muted = volume, muted
        self._gain = volume_gain(volume, muted)

    def report_play_position(self, seconds, measured_us=None):
        """Auto-sync input: Kodi says it is `seconds` into the session.

        Returns the measured error in ms (positive = Kodi plays late), or None.
        """
        s = self._session
        if s is None or seconds is None or seconds <= 0:
            return None
        measured_us = measured_us or now_us()
        actual_p0 = measured_us - int(seconds * 1_000_000) - frames_to_us(s.reader_start, s.rate)
        return (actual_p0 - (s.p0 + s.delta)) / 1000.0

    def adjust(self, error_ms):
        """Apply an auto-sync correction (ms, positive = Kodi is late)."""
        s = self._session
        if s is not None:
            s.delta += int(error_ms * 1000)
            log.info('stream: auto-sync moved timeline by %+.0f ms', error_ms)

    def close(self):
        self._stop.set()
        self.end_session()
        self._server.shutdown()
        self._server.server_close()

    # ------------------------------------------------------------ release
    def _release_loop(self):
        while not self._stop.wait(TICK):
            s = self._session
            if s is None or not self.clock.ready:
                continue
            now = now_us()
            target = us_to_frames(now - s.p0 + self.lead_us, s.rate)
            n = target - s.released
            if n <= 0:
                continue
            n = min(n, s.rate)   # at most 1 s per tick (start burst)
            due_local = s.local_due(s.released)
            want = self.clock.server_time(due_local + self.output_delay_us)
            if s.content_base is None:
                s.resync_content(want)
            err = want - s.content_us          # >0: we are behind the clock
            read = n
            if abs(err) > 20_000:
                s.resync_content(want)         # resync in one step
                s.corrections += 1
            elif abs(err) > 1_000 and now - s.last_fix > 100_000:
                read = n + 1 if err > 0 else n - 1   # drop / repeat one frame
                s.last_fix = now
                s.corrections += 1
            pcm, filled = self.store.read(s.content_us, read)
            s.content_frames += read
            if read > n:
                pcm = pcm[:n * FRAME]
            elif read < n:
                pcm = pcm + pcm[-FRAME:] if pcm else bytes(FRAME)
            s.silence_frames += n - min(filled, n)
            pcm = apply_gain(pcm, self._gain)
            with self._cond:
                if s.ended:
                    continue
                s.buf += pcm
                s.released += n
                kept_us = frames_to_us(s.released - s.buf_start, s.rate)
                if s.released > us_to_frames(KEEP_FROM_START_US, s.rate) and kept_us > KEEP_FROM_START_US:
                    drop = len(s.buf) - us_to_frames(TRIM_TO_US, s.rate) * FRAME
                    drop -= drop % FRAME
                    del s.buf[:drop]
                    s.buf_start += drop // FRAME
                self._cond.notify_all()

    # ------------------------------------------------------------- serving
    def _skip(self, handler, number, direction):
        fire = False
        if handler.command == 'GET' and direction in ('next', 'previous'):
            with self._cond:
                s = self._session
                if s is not None and s.number == number and not s.ended and not s.skipped:
                    s.skipped = fire = True
        if fire and self.on_skip:
            try:
                self.on_skip(direction)
            except Exception as e:
                log.warning('stream: skip callback failed: %s', e)
        # A short silent WAV: Kodi plays it until the new stream replaces it.
        silence = bytes(us_to_frames(SKIP_SILENCE_US, self.rate) * FRAME)
        handler.send_response(200)
        handler.send_header('Content-Type', 'audio/wav')
        handler.send_header('Content-Length', str(44 + len(silence)))
        handler.end_headers()
        if handler.command == 'GET':
            handler.wfile.write(wav_header(len(silence), self.rate) + silence)

    def _serve(self, handler, number):
        with self._cond:
            s = self._session
            if s is None or s.number != number:
                handler.send_error(404)
                return
            s.readers += 1
        try:
            handler.send_response(200)
            handler.send_header('Content-Type', 'audio/wav')
            handler.send_header('Cache-Control', 'no-cache')
            handler.send_header('Accept-Ranges', 'none')
            handler.end_headers()
            if handler.command == 'HEAD':
                return
            handler.wfile.write(wav_header(rate=s.rate))
            with self._cond:
                # Readers in the first seconds (Kodi's probe, then its
                # player) start at the beginning; a later one (Kodi
                # reopening) joins live instead of replaying old audio.
                if s.released > us_to_frames(3_000_000, s.rate):
                    pos = s.buf_start + len(s.buf) // FRAME
                else:
                    pos = s.buf_start
                s.reader_start = pos
            while not self._stop.is_set():
                with self._cond:
                    while not s.ended and pos >= s.buf_start + len(s.buf) // FRAME:
                        self._cond.wait(0.5)
                    if s.ended:
                        return
                    pos = max(pos, s.buf_start)
                    i = (pos - s.buf_start) * FRAME
                    data = bytes(s.buf[i:])
                pos += len(data) // FRAME
                handler.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with self._cond:
                s.readers -= 1


def _make_handler(pipeline):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.0'

        def log_message(self, *args):
            pass

        def do_GET(self):
            path = self.path.split('?', 1)[0]
            parts = path.strip('/').split('/')
            if len(parts) == 3 and parts[0] == 'skip' and parts[2].endswith('.wav'):
                try:
                    number = int(parts[1])
                except ValueError:
                    self.send_error(404)
                    return
                pipeline._skip(self, number, parts[2][:-len('.wav')])
                return
            if path.startswith('/stream/') and path.endswith('.wav'):
                try:
                    number = int(path[len('/stream/'):-len('.wav')])
                except ValueError:
                    self.send_error(404)
                    return
                pipeline._serve(self, number)
                return
            self.send_error(404)

        do_HEAD = do_GET

    return Handler
