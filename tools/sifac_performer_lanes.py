"""Map a SIFAC chara ID to its own facial track and lyrics lane in the song timelines.

The game keeps timeline lanes 1 to 12. Lane 1 is the all-members lane; each of lanes 2 to 12 belongs to
one chara through the per-group table at eboot 0x5e80d0: mu's uses lanes 2 to 10 for charas 1 to 9, and
Aqours and Saint Snow use lanes 2 to 10 for charas 11 to 19 and lanes 11 and 12 for charas 21 and 22.
The chara sets of the groups do not overlap, so the chara alone selects the lane.

Lyrics phoneme commands (op 5) store the lane itself. The facial commands (ops 10, 17, 20, 21 and 22)
store the track ID and the game adds one (eboot 0x9c050), so a chara's facial track ID is its lane minus one.
The facial scene score (score_scene SCD) addresses the same lane as the lyrics.
"""

_LANES = {**{chara: chara + 1 for chara in range(1, 10)},
          **{chara: chara - 9 for chara in range(11, 20)},
          21: 11, 22: 12}


def performer_lanes(chara):
    """Return ``(facial track ID, lyrics lane)`` for a SIFAC chara ID."""
    if type(chara) is not int or chara not in _LANES:
        raise ValueError("Choose a SIFAC chara ID with its own timeline lane: 1 to 9 (mu's), 11 to 19 (Aqours), "
                         "or 21 and 22 (Saint Snow).")
    lane = _LANES[chara]
    return lane - 1, lane
