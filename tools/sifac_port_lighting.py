"""Transfer a SIFAC stage's performer lighting to native SIFAS assets."""

import argparse
from contextlib import suppress
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

from sifac_lip_sync import _read, _use_modtools
from sifac_port_timeline import MAX_NATIVE_BYTES, MAX_PLAN_BYTES, _parse_plan


def export_performer_lighting(timeline, profile, duration, member_models, wrapper, main):
    """Build native light tracks and stock-derived shaders for the supplied lineup.

    `member_models` maps Elichika MemberSlot values to stock Android UnityFS bytes.
    Load the Elichika song-pack tools and ModTools on the Python path first.
    """
    from member_shader_directional import directional_lights
    from sifac_member_lighting import prepare_performer_lighting
    from sifasmv_member_costume import prepare_directional_model

    if not profile or not profile["records"]:
        raise ValueError("The selected SIFAC stage has no performer lighting.")
    positions = {slot.position for slot in member_models}
    if not positions or len(positions) != len(member_models) or 0 in positions:
        raise ValueError("Supply one stock Android model for each one-based native performer slot.")

    direction = directional_lights(profile)
    if direction and (wrapper is None or main is None):
        raise ValueError("The source has directional light. Supply both stock Android member shaders.")
    timeline, ambient = prepare_performer_lighting(timeline, profile, duration, member_slots=positions,
                                                  ambient_in_shader=bool(direction))
    donor = ambient.pop("detachedDonorLighting")
    models, receipts = {}, []
    for slot, raw in sorted(member_models.items(), key=lambda row: row[0].position):
        result, shading = raw, None
        if direction:
            result, shading = prepare_directional_model(raw, wrapper, main, profile, slot, balanced=True,
                                                        stock_color=True)
        models[slot] = result
        receipts.append({"nativeSlot": slot.position, "memberId": slot.member_id, "stockSuitId": slot.source_suit_id,
                         "sha256": sha256(result).hexdigest(), "shader": shading})
    secondary = [record["index"] for record in profile["records"] if any(record.get("color2", ())[:3])]
    return timeline, models, {"stageSha256": profile["stageSha256"], "lightSha256": profile["lightSha256"],
                              "donorLighting": donor, "memberAmbient": ambient, "models": receipts,
                              "directionalInMemberShaders": bool(direction), "unmappedSecondaryColorRecords": secondary,
                              "native_runtime_verified": False}


def _export(args):
    _use_modtools(args.modtools)
    elichika = args.elichika.resolve(strict=True)
    tools = elichika / "qa/native-mv/server"
    if not (tools / "sifac_member_light_source.py").is_file():
        raise ValueError("Choose an Elichika checkout with the native MV song-pack tools.")
    sys.path[:0] = [str(elichika), str(tools)]
    os.environ["SIFAC_TOOLS_DIR"] = str(Path(__file__).resolve().parent)

    from sifac_member_light_source import read_member_light_profile
    from sifasmv_member_costume import MAIN, WRAPPER, MemberSlot, _shader

    _, clock, _ = _parse_plan(_read(args.clock_plan, MAX_PLAN_BYTES))
    source = read_member_light_profile(args.stage_pac, expected_sha256=args.stage_sha256)
    if bool(args.member_wrapper) != bool(args.member_main):
        raise ValueError("Supply both stock Android member shaders together.")
    wrapper = _shader(args.member_wrapper, WRAPPER) if args.member_wrapper else None
    main = _shader(args.member_main, MAIN) if args.member_main else None
    members = {}
    for position, member, suit, path in args.member:
        slot = MemberSlot(args.live_id, int(position), int(member), int(suit))
        if slot in members:
            raise ValueError("Supply each native performer slot once.")
        members[slot] = _read(Path(path), MAX_NATIVE_BYTES)
    timeline, models, receipt = export_performer_lighting(_read(args.timeline, MAX_NATIVE_BYTES), source,
                                                          clock["duration_seconds"], members, wrapper, main)
    receipt["clock"] = clock
    receipt["timelineSha256"] = sha256(timeline).hexdigest()
    files = [("timeline.unity3d", timeline)]
    for slot, model in models.items():
        files.append((f"member-{slot.position}.unity3d", model))
    files.append(("receipt.json", (json.dumps(receipt, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()))
    args.output.mkdir()
    created = []
    try:
        for name, data in files:
            path = args.output / name
            with path.open("xb") as stream:
                created.append(path)
                stream.write(data)
    except BaseException:
        for path in created:
            path.unlink()
        with suppress(OSError):
            args.output.rmdir()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--elichika", type=Path, required=True)
    parser.add_argument("--modtools", type=Path, required=True)
    parser.add_argument("--live-id", type=int, required=True)
    parser.add_argument("--member", nargs=4, action="append", required=True,
                        metavar=("SLOT", "MEMBER_ID", "STOCK_SUIT_ID", "UNITYFS"))
    for option in ("clock-plan", "stage-pac", "timeline", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument("--stage-sha256")
    parser.add_argument("--member-wrapper", type=Path)
    parser.add_argument("--member-main", type=Path)
    try:
        _export(parser.parse_args())
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
