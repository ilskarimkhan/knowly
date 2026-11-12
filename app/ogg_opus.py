"""Bound Ogg Opus packet duration before a potentially billable upload."""

from fastapi import HTTPException


def validate(data, max_seconds=180):
    try:
        offset = sequence = packet_no = samples = 0
        serial = None
        pending = bytearray()
        ended = False
        while offset < len(data):
            if (
                ended
                or offset + 27 > len(data)
                or data[offset : offset + 4] != b"OggS"
                or data[offset + 4] != 0
            ):
                raise ValueError()
            flags = data[offset + 5]
            page_serial = data[offset + 14 : offset + 18]
            page_sequence = int.from_bytes(data[offset + 18 : offset + 22], "little")
            if flags & ~7 or bool(flags & 1) != bool(pending):
                raise ValueError()
            if serial is None:
                if not flags & 2 or page_sequence != 0:
                    raise ValueError()
                serial = page_serial
            elif serial != page_serial or flags & 2:
                raise ValueError()
            if page_sequence != sequence:
                raise ValueError()
            sequence += 1
            count = data[offset + 26]
            segments_start = offset + 27
            body_start = segments_start + count
            if body_start > len(data):
                raise ValueError()
            lengths = data[segments_start:body_start]
            body_end = body_start + sum(lengths)
            if body_end > len(data):
                raise ValueError()
            cursor = body_start
            for size in lengths:
                pending.extend(data[cursor : cursor + size])
                cursor += size
                if len(pending) > 1024 * 1024:
                    raise ValueError()
                if size == 255:
                    continue
                packet = bytes(pending)
                pending.clear()
                if packet_no == 0:
                    if len(packet) < 19 or not packet.startswith(b"OpusHead"):
                        raise ValueError()
                elif packet_no == 1:
                    if not packet.startswith(b"OpusTags"):
                        raise ValueError()
                else:
                    if not packet or packet.startswith((b"OpusHead", b"OpusTags")):
                        raise ValueError()
                    config, code = packet[0] >> 3, packet[0] & 3
                    frame = (
                        (480, 960, 1920, 2880)[config % 4]
                        if config < 12
                        else (480, 960)[config % 2]
                        if config < 16
                        else (120, 240, 480, 960)[config % 4]
                    )
                    frames = (
                        (1, 2, 2)[code] if code < 3 else (packet[1] & 63 if len(packet) > 1 else 0)
                    )
                    if not frames or frame * frames > 5760:
                        raise ValueError()
                    samples += frame * frames
                    if samples > max_seconds * 48000 + 5760:
                        raise HTTPException(413, {"code": "VOICE_TOO_LONG"})
                packet_no += 1
            ended = bool(flags & 4)
            offset = body_end
        if not ended or pending or packet_no < 3 or not samples:
            raise ValueError()
        return samples / 48000
    except (IndexError, TypeError, ValueError):
        raise HTTPException(415, {"code": "VOICE_UNSUPPORTED"}) from None
