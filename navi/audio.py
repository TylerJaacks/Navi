"""The game's sound, as the DS streams it to the navi (`ts` messages).

The DS records its own sound output and sends it as IMA ADPCM: mono, 4 bits a sample, high
nibble first, 11000 samples a second, in blocks of 240 bytes, with no block headers (the
predictor carries on from block to block and starts from zero when a stream starts).  The
encoder is at 0x020D1534 in the game; the rate comes from 0x020D1A0C (11 samples per ms).

Music and effects named in `ls` messages (S-MUSIC1.MAD and so on) are files kept on the
real navi; they are not on the cartridge and cannot be played here.
"""
from __future__ import annotations

import queue
import struct
import subprocess
import threading
import wave

RATE = 11000

STEPS = (7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60,
         66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337,
         371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552,
         1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894,
         6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350,
         22385, 24623, 27086, 29794, 32767)
INDEX_MOVE = (-1, -1, -1, -1, 2, 4, 6, 8)


class Decoder:
    """IMA ADPCM to signed 16-bit little-endian samples."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.sample, self.index = 0, 0

    def decode(self, data: bytes) -> bytes:
        sample, index = self.sample, self.index
        out = []
        for byte in data:
            for code in (byte >> 4, byte & 15):
                step = STEPS[index]
                diff = step >> 3
                if code & 4:
                    diff += step
                if code & 2:
                    diff += step >> 1
                if code & 1:
                    diff += step >> 2
                sample = sample - diff if code & 8 else sample + diff
                sample = max(-32768, min(32767, sample))
                index = max(0, min(88, index + INDEX_MOVE[code & 7]))
                out.append(sample)
        self.sample, self.index = sample, index
        return struct.pack(f"<{len(out)}h", *out)


def encode(samples) -> bytes:
    """The game's encoder, for tests: an even number of 16-bit samples to ADPCM bytes."""
    sample, index, out, high = 0, 0, bytearray(), None
    for want in samples:
        step = STEPS[index]
        diff, code, delta = want - sample, 0, step >> 3
        if diff < 0:
            code, diff = 8, -diff
        for bit, size in ((4, step), (2, step >> 1), (1, step >> 2)):
            if diff >= size:
                code |= bit
                diff -= size
                delta += size
        sample = max(-32768, min(32767, sample - delta if code & 8 else sample + delta))
        index = max(0, min(88, index + INDEX_MOVE[code & 7]))
        if high is None:
            high = code
        else:
            out.append(high << 4 | code)
            high = None
    return bytes(out)


def wav_header(frames: int = 0x7FFFF000 // 2) -> bytes:
    """A WAV header; the default length is "as long as it can say", for an endless stream."""
    size = frames * 2
    return (b"RIFF" + struct.pack("<I", 36 + size) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE * 2, 2, 16) + b"data" + struct.pack("<I", size))


class Sound:
    """Decodes the stream and hands the samples to whoever is listening."""

    def __init__(self, log=print) -> None:
        self._dec = Decoder()
        self._lock = threading.Lock()
        self._listeners: list[queue.Queue] = []
        self._player = None
        self._wav = None
        self.log = log
        self.seconds = 0.0          # sound received so far

    def start_stream(self) -> None:
        self._dec.reset()

    def feed(self, adpcm: bytes) -> None:
        pcm = self._dec.decode(adpcm)
        self.seconds += len(pcm) / 2 / RATE
        with self._lock:
            for q in self._listeners:
                try:
                    q.put_nowait(pcm)
                except queue.Full:          # a listener that stopped reading: drop its oldest
                    try:
                        q.get_nowait()
                        q.put_nowait(pcm)
                    except (queue.Empty, queue.Full):
                        pass
            if self._wav:
                self._wav.writeframes(pcm)
            player = self._player
        if player:
            try:
                player.stdin.write(pcm)
                player.stdin.flush()
            except (OSError, ValueError):
                self.log("the sound player stopped; no more sound will be sent to it")
                with self._lock:
                    self._player = None

    # -- where it goes -------------------------------------------------------
    def listen(self) -> queue.Queue:
        """A queue of sample blocks, for the web page's player.  Pass it to `leave` when done."""
        q: queue.Queue = queue.Queue(maxsize=200)
        with self._lock:
            self._listeners.append(q)
        return q

    def leave(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._listeners:
                self._listeners.remove(q)

    def play_with(self, command: str) -> None:
        """Pipe raw samples (16-bit little-endian, mono, 11000 Hz) into a player program."""
        self._player = subprocess.Popen(command, shell=True, stdin=subprocess.PIPE)

    def record(self, path: str) -> None:
        self._wav = wave.open(path, "wb")
        self._wav.setnchannels(1)
        self._wav.setsampwidth(2)
        self._wav.setframerate(RATE)

    def close(self) -> None:
        with self._lock:
            if self._wav:
                self._wav.close()
                self._wav = None
            if self._player:
                try:
                    self._player.stdin.close()
                except OSError:
                    pass
                self._player = None


def _selftest() -> None:
    import math
    tone = [round(12000 * math.sin(i * 2 * math.pi * 440 / RATE)) for i in range(4400)]
    pcm = Decoder().decode(encode(tone))
    got = struct.unpack(f"<{len(tone)}h", pcm)
    worst = max(abs(a - b) for a, b in zip(tone[200:], got[200:]))
    assert worst < 1500, worst                       # ADPCM is lossy; a tone survives closely
    d = Decoder()                                     # block boundaries do not matter
    data = encode(tone)
    assert d.decode(data[:100]) + d.decode(data[100:]) == pcm
    print(f"audio self-test OK (worst error {worst} of 12000)")


if __name__ == "__main__":
    _selftest()
