import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from pathlib import Path

import encoder


class CropTest(unittest.IsolatedAsyncioTestCase):
    async def test_borders(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "source.mp4"
            dst = Path(folder) / "note.mp4"
            for pattern, zoom in [
                ("white:s=160x240,pad=320:320:80:40", True),
                ("white:s=320x180,pad=320:320:0:70", True),
                ("white:s=180x320,pad=320:320:70:0", True),
                ("white:s=320x240,pad=320:320:0:40:color=0x0e0e0e", True),
                ("white:s=320x240,pad=320:320:0:40,drawbox=w=30:h=320:t=fill:color=black:enable='lt(t,0.7)'", True),
                ("white:s=320x240,pad=320:320:0:40,drawbox=w=320:h=320:t=fill:color=black:enable='between(t,0.9,1.1)'", True),
                ("white:s=320x320", False),
                ("black:s=320x320", False),
                ("white:s=320x320,drawbox=w=60:h=320:t=fill:color=black:enable='lt(t,1)'", False),
            ]:
                with self.subTest(pattern=pattern):
                    def ffmpeg(*args):
                        return subprocess.check_output([
                            encoder.FFMPEG_EXE, "-v", "error", "-y", *args
                        ])

                    ffmpeg("-f", "lavfi", "-i", "color=" + pattern, "-t", "2", str(src))
                    info = await encoder.probe(src, safe=True)
                    crop = await encoder.detect_crop(src, info, safe=True)
                    self.assertEqual(crop != encoder._CENTER, zoom)
                    if zoom:
                        async def check_note(path, side):
                            pixels = ffmpeg("-i", str(path), "-frames:v", "1",
                                            "-pix_fmt", "gray", "-f", "rawvideo", "-")
                            self.assertEqual(len(pixels), side ** 2)
                            self.assertGreater(pixels[side//2], 220)
                            self.assertGreater(pixels[-side//2], 220)

                        await encoder.render_and_send(src, dst, info, check_note, safe=True)

    async def test_split_order_and_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "long.mp4"
            dst = Path(folder) / "note.mp4"

            def ffmpeg(*args):
                return subprocess.check_output([encoder.FFMPEG_EXE, "-v", "error", *args])

            ffmpeg("-f", "lavfi", "-i", "color=red:s=160x160:r=4:d=62,"
                   "drawbox=color=blue:t=fill:enable='gte(t,31)'",
                   "-f", "lavfi", "-i", "sine=duration=62", str(src))
            colors = []

            async def send(path, side):
                note = await encoder.probe(path)
                self.assertTrue(note.has_audio)
                self.assertAlmostEqual(note.duration, 31, delta=0.25)
                pixels = ffmpeg("-i", str(path), "-frames:v", "1", "-pix_fmt",
                                "rgb24", "-f", "rawvideo", "-")
                colors.append("red" if pixels[0] > pixels[2] else "blue")

            await encoder.process_video(src, dst, await encoder.probe(src), send, safe=True)
            self.assertEqual(colors, ["red", "blue"])

    async def test_hardware_fallback(self):
        info = encoder.MediaInfo(120, 480, True)
        encode = AsyncMock(side_effect=[RuntimeError("no driver"), 42, 43])
        send = AsyncMock()
        with patch.object(encoder, "_HARDWARE", ["h264_nvenc"]), \
             patch.object(encoder, "_unavailable", set()), \
             patch.object(encoder, "detect_crop", AsyncMock(return_value=encoder._CENTER)), \
             patch.object(encoder, "encode", encode):
            await encoder.process_video(Path("src"), Path("dst"), info, send)
        self.assertEqual([call.kwargs["codec"] for call in encode.await_args_list],
                         ["h264_nvenc", "libx264", "libx264"])
        self.assertEqual(send.await_count, 2)
        self.assertEqual([p.offset for p in encoder.parts(info)], [0, 60])
