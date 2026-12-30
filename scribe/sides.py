"""The two sides of a recording that takes the computer's sound too, laid beside each other as the channels of one file."""

import array

MICROPHONE = "microphone"
SIDES = (MICROPHONE, "computer")
"""The channels, in their order in the file."""
SAMPLE = 2
"""Bytes."""


class Weave:
    """Two streams of 16-bit mono samples made into one of stereo, by when each arrived. A side that comes back more than
    `late` bytes behind the other sent nothing meanwhile: it is silent there, and what it sends lies where the other then
    is. The other waits for it no longer than `apart` bytes."""

    def __init__(self, apart: int, late: int):
        self.apart, self.late = apart, late
        self.waiting = [bytearray(), bytearray()]
        self.away = [True, True]

    def add(self, side: int, chunk: bytes) -> bytes:
        """The stereo sound that is complete now that chunk arrived."""
        mine, other = self.waiting[side], self.waiting[1 - side]
        behind = len(other) - len(mine) - len(chunk)
        if behind > (0 if self.away[side] else self.late):
            mine += bytes(behind)
        self.away[side] = False
        mine += chunk
        if len(mine) - len(other) > self.apart:
            other += bytes(len(mine) - len(other))
            self.away[1 - side] = True
        return self.take(min(len(mine), len(other)))

    def rest(self) -> bytes:
        """What waits, the shorter side silent to its end; what comes later starts anew."""
        self.away = [True, True]
        longest = max(map(len, self.waiting))
        for side in self.waiting:
            side += bytes(longest - len(side))
        return self.take(longest)

    def take(self, size: int) -> bytes:
        size -= size % SAMPLE
        both = array.array("h", bytes(2 * size))
        for n, side in enumerate(self.waiting):
            both[n::2] = array.array("h", bytes(side[:size]))
            del side[:size]
        return both.tobytes()
