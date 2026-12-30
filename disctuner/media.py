"""Which discs DiscTuner can calibrate, and how each family is handled.

The three families differ in how disc-probe measures them, not in how DiscTuner drives it:
`--media` selects disc-probe's own defaults for the test pattern, read speed and measurement.
What is kept here is only what DiscTuner itself has to know.
"""

from __future__ import annotations

from dataclasses import dataclass

SECTOR_BYTES = 2048


@dataclass(frozen=True)
class Family:
    key: str  # disc-probe's --media value
    name: str
    pattern_file: str
    pattern_sectors: int  # disc-probe's default pattern length for this family
    close_margin: int  # sectors a burner needs beyond the image to close the disc
    write_speed: int  # IMAPI multiples of 1x; 0 lets the drive choose
    burn_minutes: int  # at write_speed, for the estimate before a run; 0 when the drive chooses
    geo_args: tuple[str, ...]  # extra `geo` arguments beyond --media, --drive and --speed
    keep_pattern: bool  # False when the pattern is too large to leave on disk
    speeds: tuple[str, ...]  # read speeds to try in turn; "" is disc-probe's default
    note: str = ""  # a caveat to show with the finished calibration

    def pattern_length(self, capacity: int) -> int:
        """Sectors to burn: the default, or less on a smaller disc (a 74-minute CD, say)."""
        if capacity and self.pattern_sectors + self.close_margin > capacity:
            return capacity - self.close_margin
        return self.pattern_sectors


FAMILIES: dict[str, Family] = {
    "dvd": Family(
        key="dvd", name="DVD", pattern_file="random.iso", pattern_sectors=2_295_104, close_margin=0,
        write_speed=4, burn_minutes=14, geo_args=(), speeds=("keep", "5540", "3324"), keep_pattern=True,
    ),
    "cd": Family(
        key="cd", name="CD", pattern_file="cd-random.iso", pattern_sectors=359_600, close_margin=247,
        write_speed=8, burn_minutes=10, geo_args=(), speeds=("2822", "4234", "1411"), keep_pattern=True,
        note="On a CD, one constant can't be measured this way, so straight lines may come out slightly twisted. "
             "Run Fine calibration once in DiscImageStudio, with a second blank from the pack, to remove that.",
    ),
    "bd": Family(
        key="bd", name="Blu-ray", pattern_file="bd-random.iso", pattern_sectors=12_219_392, close_margin=0,
        write_speed=0, burn_minutes=0, geo_args=("--bd-zones", "25"),
        # Only a constant rotation speed can place a picture; disc-probe suggests 17980 to reach it.
        speeds=("17980", ""), keep_pattern=False,
        note="Blu-ray calibration is experimental. Burn a test picture before one you care about.",
    ),
}


@dataclass(frozen=True)
class Profile:
    """A disc type as the drive reports it (MMC current profile)."""

    label: str
    family: str  # key of FAMILIES, or "" when the disc cannot be calibrated
    rewritable: bool = False
    reason: str = ""  # why it is unsupported


REASON_DUAL_LAYER = "Dual-layer discs can't be calibrated. Use a single-layer disc."
_UNSUPPORTED_READONLY = "This kind of disc can't be burned here. Use a blank CD-R, DVD-R, DVD+R or BD-R."

PROFILES: dict[int, Profile] = {
    0x08: Profile("CD-ROM", "", reason=_UNSUPPORTED_READONLY),
    0x09: Profile("CD-R", "cd"),
    0x0A: Profile("CD-RW", "cd", rewritable=True),
    0x10: Profile("DVD-ROM", "", reason=_UNSUPPORTED_READONLY),
    0x11: Profile("DVD-R", "dvd"),
    0x12: Profile("DVD-RAM", "", reason=_UNSUPPORTED_READONLY),
    0x13: Profile("DVD-RW", "dvd", rewritable=True),
    0x14: Profile("DVD-RW", "dvd", rewritable=True),
    0x15: Profile("DVD-R DL", "", reason=REASON_DUAL_LAYER),
    0x16: Profile("DVD-R DL", "", reason=REASON_DUAL_LAYER),
    0x1A: Profile("DVD+RW", "dvd", rewritable=True),
    0x1B: Profile("DVD+R", "dvd"),
    0x2A: Profile("DVD+RW DL", "", reason=REASON_DUAL_LAYER),
    0x2B: Profile("DVD+R DL", "", reason=REASON_DUAL_LAYER),
    0x40: Profile("BD-ROM", "", reason=_UNSUPPORTED_READONLY),
    0x41: Profile("BD-R", "bd"),
    0x42: Profile("BD-R", "bd"),
    0x43: Profile("BD-RE", "bd", rewritable=True),
}


def profile_for(code: int | None, name: str = "") -> Profile:
    if code in PROFILES:
        return PROFILES[code]
    return Profile(name or "Unknown disc", "", reason="DiscTuner doesn't recognise this disc type.")
