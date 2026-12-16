"""DSP accuracy checks, independent of the fake provider."""
import io
import unittest

import numpy as np
import soundfile as sf

from gamescore.audio import cut, read_pcm


def signal():
    # Deliberately non-periodic at loop endpoints.
    t = np.arange(12 * 24000) / 24000
    x = 0.22 * np.sin(2*np.pi*443.2*t)
    buf = io.BytesIO()
    sf.write(buf, x, 24000, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class AudioTests(unittest.TestCase):
    def test_fractional_grid_no_drift(self):
        data = signal()
        pcm, rate = read_pcm(data)
        loop, _, report = cut(data, 5, 127.42, 313, 0, -20)
        n = round(5 * 240 * rate / 127.42)
        self.assertEqual(len(loop), n)
        np.testing.assert_allclose(loop, pcm[313:313+n] * report["gain"], atol=1e-6)

    def test_blend_uses_postroll_and_preserves_length(self):
        data = signal()
        pcm, rate = read_pcm(data)
        loop, _, report = cut(data, 4, 128, 1211, 10, -20)
        n = round(4 * 240 * rate / 128)
        self.assertEqual(len(loop), n)
        self.assertAlmostEqual(loop[0,0], pcm[n+1211,0]*report["gain"], places=6)
        self.assertAlmostEqual(loop[239,0], pcm[1211+239,0]*report["gain"], places=6)
        self.assertEqual(report["blend_frames"], 240)

    def test_too_short_not_padded(self):
        with self.assertRaises(ValueError):
            cut(signal(), 8, 128, 0, 10, -18)
