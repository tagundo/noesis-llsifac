"""Measure I and I-small at an identified lip seam in an original SIFAC head."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
import sys

from sifac_bmarc import parse_bmarc


SCHEMA = "sifac-lip-geometry/1"


def measure_geometry(head_raw, *, head_name, performer_id, mesh_name, upper_vertex, lower_vertex):
    """Return vertical openings in original bind-space units and their ratio.

    Select vertices on the upper and lower lip at the same point along the
    closed lip seam. The exact archive, mesh and vertex indices identify the
    landmarks without relying on vertex indices shared across characters.
    """
    original = re.fullmatch(r"mod_([0-9]{2})_[A-Za-z]+(?:\.bmarc)?", head_name)
    if original is None or type(performer_id) is not int or int(original[1]) != performer_id:
        raise ValueError("Choose the original character BMARC for the specified performer ID.")
    parsed = parse_bmarc(head_raw, head_name)
    matches = [mesh for mesh in parsed.model.submeshes if mesh.name == mesh_name] if parsed.model else []
    if len(matches) != 1:
        raise ValueError("Choose a unique face mesh from the original character head.")
    mesh = matches[0]

    if (upper_vertex == lower_vertex
            or any(type(index) is not int or not 0 <= index < len(mesh.positions)
                   for index in (upper_vertex, lower_vertex))):
        raise ValueError("Choose two distinct valid lip seam vertex indices.")
    neutral = mesh.positions[upper_vertex].y - mesh.positions[lower_vertex].y
    openings = []
    for suffix in ("_i", "_i_small"):
        morphs = [target for target in mesh.morphs if target.name == mesh_name + suffix]
        if len(morphs) != 1 or len(morphs[0].position_deltas) != len(mesh.positions):
            raise ValueError(f"The original face mesh has no complete {suffix} blend shape.")
        deltas = morphs[0].position_deltas
        difference = mesh.bind_transform.transform_vector(deltas[upper_vertex] - deltas[lower_vertex])
        openings.append(neutral + difference.y)
    opened_i, opened_i_small = openings
    if (not all(isfinite(value) for value in (neutral, *openings))
            or not neutral < opened_i_small < opened_i):
        raise ValueError("Those landmarks do not measure a positive I-small opening below full I.")

    return {
        "schema": SCHEMA,
        "performerId": performer_id,
        "headSha256": sha256(head_raw).hexdigest(),
        "headName": head_name,
        "meshName": mesh_name,
        "upperLipVertex": upper_vertex,
        "lowerLipVertex": lower_vertex,
        "neutralAperture": neutral,
        "iAperture": opened_i,
        "iSmallAperture": opened_i_small,
        "iSmallApertureRatio": (opened_i_small - neutral) / (opened_i - neutral),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("head", type=Path, help="original character mod_NN_name.bmarc")
    parser.add_argument("--performer", type=int, required=True, help="physical SIFAC member ID")
    parser.add_argument("--mesh", required=True, help="exact name of the source face mesh")
    parser.add_argument("--upper-vertex", type=int, required=True, help="upper lip vertex index")
    parser.add_argument("--lower-vertex", type=int, required=True, help="lower lip vertex index")
    parser.add_argument("--output", type=Path, help="output profile file (default: stdout)")
    args = parser.parse_args(argv)
    try:
        profile = measure_geometry(args.head.read_bytes(), head_name=args.head.name,
                                   performer_id=args.performer, mesh_name=args.mesh,
                                   upper_vertex=args.upper_vertex, lower_vertex=args.lower_vertex)
        output = json.dumps(profile, indent=2) + "\n"
        if args.output:
            args.output.write_text(output, encoding="utf-8")
        else:
            sys.stdout.write(output)
    except (OSError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
