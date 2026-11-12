"""The cloud upload bound comes from Opus packets, not sender duration metadata."""

import unittest

from fastapi import HTTPException

from app.ogg_opus import validate
from tests import test_telegram_voice as fixture


def page(sequence, flags, packets, serial=1):
    return (
        b"OggS"
        + bytes([0, flags])
        + bytes(8)
        + serial.to_bytes(4, "little")
        + sequence.to_bytes(4, "little")
        + bytes(4)
        + bytes([len(packets)])
        + bytes(len(item) for item in packets)
        + b"".join(packets)
    )


def make_ogg(count):
    result = page(0, 2, [b"OpusHead" + bytes(11)]) + page(1, 0, [b"OpusTags"])
    sequence = 2
    while count:
        n = min(count, 255)
        count -= n
        result += page(sequence, 4 if count == 0 else 0, [b"\x18"] * n)
        sequence += 1
    return result


class OggOpus(unittest.TestCase):
    def test_real_opus_and_duration_limit(self):
        self.assertGreater(validate(fixture.VOICE_OGG), 0)
        self.assertLessEqual(validate(make_ogg(3000)), 180)
        with self.assertRaises(HTTPException):
            validate(make_ogg(3003))

    def test_truncated_and_chained_streams_are_rejected(self):
        for data in (b"OggS", fixture.VOICE_OGG[:-1], make_ogg(1) + make_ogg(1)):
            with self.subTest(size=len(data)), self.assertRaises(HTTPException):
                validate(data)
