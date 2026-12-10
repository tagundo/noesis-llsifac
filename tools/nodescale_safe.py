"""nodescale_safe: keep SIFAS LiveCoreMemberNodeScaling visible in SIFAC->SIFAS MV ports, for any character/costume.

Two parts:

travel_on_move(tree)          member body AnimationClip typetree, edited in place (pure dense clips only).
travel_on_move_bundle(plain)  the same on every member body clip of one plaintext UnityFS bundle, with checks.
  Moves the horizontal travel off Reference/Move/Hips_Position (a child of Move, so it is multiplied by the suit's
  Move scale) onto Reference/Move localPosition (outside Move's own scale), exactly the stock SIFAS form:
      Move.localPosition          = (Move_x + HP_x - REST_X, Move_y, Move_z + HP_z - REST_Z)
      Hips_Position.localPosition = (REST_X, HP_y, REST_Z)            (X/Z constant, Y untouched)
  No division, no suit value, no scale binding.  At Move scale 1 the world pelvis is unchanged (residual < 1e-6 m);
  at Move scale s the travel is unchanged and only the pelvis rest offset REST scales (by design, as in stock).
  REST = the stock rig rest of Hips_Position: X = -0.0 (bits 80000000), Z = 0.00407619122415781 (bits 3b859192).
  Anchors:
    - 59 of 61 scanned suit prefabs (57 stock CDN suits + 4 local): data/nodescale_data.json rootChainRest
      (the other 2: Z 0.00408, a 3.8 um difference);
    - noesis-llsifac tools/data/sifas_core_skeleton.json (sha256 324a9d17...) Hips_Position pos (0, 0.896229, 0.0040762)
      (that 7-digit text rounds to float32 3b8591a5, 9e-9 m from the prefab value; the prefab bits are used);
    - frame 0 of the converted 0540 R28 / 0550 R5 / Daring R16 bodies (the bakers start at the rig rest);
    - stock 10015 clip ch*_so0015: Hips_Position X -0..-0, Z 0.00407619 constant
      (nodescale-shape/data/out/bindings/bindings_stock10015_body_0N.tsv:2, sha256 5bd01c9a...);
    - Susume 0340 R18 (device-verified, run 48008153191): X -0.0, Z 0.00407619 (nodescale-safe/map/out/body_roots.json);
    - noesis 94d1883 _stage_position_curves (sifac_anim_retarget.py:763-773) uses the rig rest.
  Frame 0 is NOT used: a source start offset is placement (travel), and on Hips_Position it would scale with Move.
  Move's own rest is (-0, 0, 0) with identity rotation and unit scale in all 61 scanned suits except one prefab
  whose rest scale is 0.927 (rootChainRest), so a missing Move lane is read as (0, 0, 0) and identity.
  A Move rotation, Euler or scale curve, or any curve on Reference or the model root, STOPs the transform.
  Inputs known to carry a baked counter-scale (KNOWN_DIVIDED) are refused: start from the undivided predecessor.

gate(pack) -> list of violations (also the CLI "gate", exit status 1 on any violation):
  R1 any scale binding on a member node (any clip), or any scale binding in a member clip;
  R2 Hips_Position X or Z not constant in a member body clip (R2b: constant, but more than 5e-6 m from every stock
     constant layout: X -0; Z REST, or Z 0 as in stock10015 body clips Ih / -a, see STOCK_HP_CONSTANTS);
  R3 any curve on a node/attribute that the shipped or the 61 scanned suits' NodeScaling sets, other than the
     native animation set = the (path, attribute) pairs that stock SIFAS member body clips animate
     (13 stock binding tables in data/nodescale_data.json; for suit-driven nodes this allows only
     Hips_Position position, which 3 stock suits also set and every stock body clip animates);
  R4 anything that pins Move scale: a compiled LiveMemberScalingTrack with a clip of non-zero intensity, or any
     clip binding Reference/Move scale;
  R5 a value baked from one character's suit, or a root motion that is not proven to be the undivided source:
     (a) with --reference (the undivided source pack) and/or --source-travel (the source root motion a converter
         baked from), each member body clip's world root W = model root + Reference + Reference/Move +
         Hips_Position localPosition (Move scale 1, metres) is compared per frame with the source S:
         - any frame with |W - S| > 1e-6 m fails (the same as comparing the travel relative to REST, W-REST vs
           S-REST), unless an explicit allowlist entry names the clip and gives a reason (--allow-travel-diff);
         - a constant ratio != 1 fails whatever the allowlist says (a division); it is looked for on the travel
           relative to REST (W-REST vs S-REST: a division on the Reference/Move lane), on the absolute X/Z (a
           division of Move and Hips_Position together) and on the absolute Y, and named when it equals a suit
           Move value (data suitMoveValues, 14 values 0.927..1.059);
         - a body clip with no comparable reference clip and no source samples fails (nothing proves it).
         Without --reference / --source-travel, R5a is reported as not evaluated (a pack alone cannot show a
         division baked into the Reference/Move lane); --require-proof turns that into a failure.
     (b) a constant Hips_Position X/Z equal to REST / a suit Move value.

publish(staged, delivery, ...) (also the CLI "publish"): gate the pack a builder wrote under staging_path(delivery)
  and rename it to the delivery name only when the gate passes; on a violation it is renamed to
  DELIVERY.gate-failed, so a failing build never leaves a pack under its delivery name.

root_motion_violations(tree, source, where) / clip_violations(..., source_travel=...): the reference-free mode for
  converters: compare one clip's world root with the source root motion samples it was baked from.

usage:
  python3 -I -B nodescale_safe.py gate PACK [--reference PACK] [--source-travel JSON] [--allow-travel-diff CLIP=REASON]
                                            [--require-proof] [--json OUT]
  python3 -I -B nodescale_safe.py publish STAGED_PACK DELIVERY_PACK [the gate options]
  python3 -I -B nodescale_safe.py transform IN_PLAIN_BUNDLE OUT_PLAIN_BUNDLE [--receipt OUT_JSON]
  --source-travel JSON = {"clips": {"<clip name>": [[x, y, z] or [x, z] per clip frame, ...]}}: the pelvis position
  relative to the member root at Move scale 1 that the converter baked the clip from.
Downloaded pack data is untrusted: run with python3 -I -B and keep this file outside the data directories.
"""
from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import sys
import zipfile
from zlib import crc32

import numpy as np

HERE = Path(__file__).resolve().parent
DATA_PATH = HERE / 'data' / 'nodescale_data.json'

MOVE_PATH = 'Reference/Move'
HP_PATH = 'Reference/Move/Hips_Position'
HIPS_PATH = HP_PATH + '/Hips'
REFERENCE_PATH = 'Reference'
MOVE, HP, HIPS, REFERENCE, ROOT = (crc32(p.encode()) for p in (MOVE_PATH, HP_PATH, HIPS_PATH, REFERENCE_PATH, ''))
POSITION, ROTATION, SCALE, EULER = 1, 2, 3, 4
WIDTH = {POSITION: 3, ROTATION: 4, SCALE: 3, EULER: 3}
ATTR_NAME = {POSITION: 'position', ROTATION: 'rotation', SCALE: 'scale', EULER: 'euler'}
TRANSFORM = 4


def f32(x):
    return float(np.float32(x))


REST_X = f32(-0.0)
REST_Z = f32(0.00407619122415781)           # float32 bits 3b859192 (prefab rest, Susume R18 constant)
REST_TOLERANCE_M = 5e-6                      # covers the 0.00408 prefab variant (3.8e-6 m)
EXACT_RESIDUAL_M = 1e-6
# Constant Hips_Position X/Z layouts that stock SIFAS member body clips use (no travel on Hips_Position; the travel is
# on Reference/Move).  nodescale-shape/data/out/bindings TSVs, row 1 (Reference/Move/Hips_Position localPosition):
#   X -0..-0 in all 13 stock tables;
#   Z 0.00407619 in stock10001 ch0001..ch0009 (e.g. bindings_stock10001_ch0001.tsv sha256 884045eb...) and
#     stock10015 body 0N (5bd01c9a...), 0.00408 in stock12035 body UGp (a37da22a..., within REST_TOLERANCE_M);
#   Z 0..0 in stock10015 body Ih (06c31b77...) and stock10015 body -a (aa06274c...).
STOCK_HP_CONSTANTS = {'X': (REST_X,), 'Z': (REST_Z, 0.0)}
TRAVEL_DIFF_M = 1e-6                         # R5a: largest per-frame world root difference vs the source
RATIO_MIN_TRAVEL_M = 0.05                    # R5a ratio: frames whose source travel reaches 5 cm
RATIO_MIN_COMPONENT_M = 1e-3                 # ... and components of at least 1 mm
RATIO_SPREAD_MAX = 1e-5                      # a ratio whose p99 spread is below this is one constant ratio
RATIO_MIN_SAMPLES = 8

# Plaintext body bundles that already carry the rejected Hips_Position / Move_s division (never a transform input).
KNOWN_DIVIDED = {
    '19430e922d3d41556f8cd3d72e1b28d8f52ecbe930fc1a524eddda69b55b8ca2':
        'Daring R17 body 44f7737d (Hips_Position X/Z / 1.015, Maki; daring tools r15_env.py:62 r17Body)',
    'e785a65684f558e49237cc09d98c095bc9e5c12f17800dc6f3c1a8960c91217a':
        '0540 R29 proto body ccb2687b (/ 0.963, Nico; othermv PLAN.txt section 6 B)',
    '431dc976735f6af5e8982f4ae683814397502c0c37e480d20e3a27f2e455ecda':
        '0550 R6-PROTO body 8c193188 (/ 0.985, Honoka; othermv PLAN.txt section 5 B)',
}


class Stop(SystemExit):
    pass


def require(condition, message):
    if not condition:
        raise Stop(message)


def load_data():
    return json.loads(DATA_PATH.read_text())


# ------------------------------------------------------------------------------------------- clip curve layout

def _width(binding):
    if binding['typeID'] == TRANSFORM:
        return WIDTH.get(binding['attribute'], 1)
    return 1


def curve_layout(tree):
    """[(binding, first curve index, width)] in Unity's curve-index space (streamed, then dense, then constant)."""
    out, index = [], 0
    for binding in tree['m_ClipBindingConstant']['genericBindings']:
        if binding.get('isPPtrCurve'):
            continue
        width = _width(binding)
        out.append((binding, index, width))
        index += width
    return out, index


def _streamed_keys(words):
    """Unity StreamedClip: frames of (time f32, count u32, count * (curve i32, coeff f32[4]))."""
    raw = struct.pack(f'<{len(words)}I', *words)
    keys, pos = {}, 0
    while pos < len(raw):
        time, count = struct.unpack_from('<fI', raw, pos)
        pos += 8
        for _ in range(count):
            curve, a, b, c, d = struct.unpack_from('<i4f', raw, pos)
            pos += 20
            keys.setdefault(curve, []).append((time, a, b, c, d))
    return keys


class Curves:
    """Per-curve access to a muscle clip: constant test and dense sample columns."""

    def __init__(self, tree):
        packed = tree['m_MuscleClip']['m_Clip']['data']
        self.streamed_count = packed['m_StreamedClip']['curveCount']
        dense = packed['m_DenseClip']
        self.dense_count, self.frames = dense['m_CurveCount'], dense['m_FrameCount']
        self.constant = packed['m_ConstantClip']['data']
        self.dense = None
        if self.dense_count and self.frames and len(dense['m_SampleArray']) == self.frames * self.dense_count:
            self.dense = np.asarray(dense['m_SampleArray'], dtype=np.float32).reshape(self.frames, self.dense_count)
        self.streamed = _streamed_keys(packed['m_StreamedClip']['data']) if self.streamed_count else {}

    def section(self, curve):
        if curve < self.streamed_count:
            return 'streamed', curve
        curve -= self.streamed_count
        if curve < self.dense_count:
            return 'dense', curve
        return 'constant', curve - self.dense_count

    def column(self, curve):
        kind, local = self.section(curve)
        if kind == 'dense' and self.dense is not None:
            return self.dense[:, local]
        if kind == 'constant':
            return np.asarray([self.constant[local]], dtype=np.float32)
        return None

    def constant_value(self, curve):
        """(is_constant, value or None) for one curve."""
        kind, local = self.section(curve)
        if kind == 'constant':
            return True, f32(self.constant[local])
        if kind == 'dense':
            if self.dense is None:
                return False, None
            col = self.dense[:, local]
            same = bool(np.all(col.view(np.uint32) == col[0].view(np.uint32))) or bool(np.all(col == col[0]))
            return same, (float(col[0]) if same else None)
        keys = self.streamed.get(curve, [])
        if not keys:
            return False, None
        same = all(a == b == c == 0 for _, a, b, c, _ in keys) and len({d for *_, d in keys}) == 1
        return same, (keys[0][4] if same else None)


# --------------------------------------------------------------------------------------------- the transform

def _dense_lanes(tree):
    muscle = tree['m_MuscleClip']
    packed = muscle['m_Clip']['data']
    dense = packed['m_DenseClip']
    table = tree['m_ClipBindingConstant']
    frames, curves = dense['m_FrameCount'], dense['m_CurveCount']
    require(not tree['m_Legacy'] and not tree['m_Compressed']
            and not packed['m_StreamedClip']['curveCount'] and not packed['m_StreamedClip']['data']
            and not packed['m_ConstantClip']['data'] and not table['pptrCurveMapping']
            and not muscle['m_ValueArrayReferencePose'] and type(frames) is int and frames >= 2
            and len(dense['m_SampleArray']) == frames * curves and len(muscle['m_ValueArrayDelta']) == curves
            and dense['m_BeginTime'] == 0 and muscle['m_StartTime'] == 0,
            'STOP: the member clip is not a pure dense sample grid (only those are transformed).')
    lanes, order, offset = {}, [], 0
    for index, binding in enumerate(table['genericBindings']):
        attribute = binding['attribute']
        key = (binding['path'] & 0xFFFFFFFF, attribute)
        require(binding['typeID'] == TRANSFORM and attribute in WIDTH and key not in lanes
                and not binding['customType'] and not binding['isPPtrCurve'] and not binding['script']['m_PathID'],
                'STOP: a member clip binding is not a unique Transform lane.')
        lanes[key] = (index, offset, WIDTH[attribute])
        order.append(key)
        offset += WIDTH[attribute]
    require(offset == curves, 'STOP: the member clip bindings do not match the dense lanes.')
    return dense, lanes, order


def _neutral_root_motion(tree):
    muscle = tree['m_MuscleClip']
    identity = {'t': {'x': 0.0, 'y': 0.0, 'z': 0.0}, 'q': {'x': 0.0, 'y': 0.0, 'z': 0.0, 'w': 1.0},
                's': {'x': 1.0, 'y': 1.0, 'z': 1.0}}
    zero = {'x': 0.0, 'y': 0.0, 'z': 0.0}
    return (not tree['m_HasGenericRootTransform'] and not tree.get('m_HasMotionFloatCurves')
            and tree['m_Bounds'] == {'m_Center': zero, 'm_Extent': zero}
            and muscle['m_AverageSpeed'] == zero and muscle['m_AverageAngularSpeed'] == 0
            and all(muscle[key] == identity for key in ('m_StartX', 'm_StopX', 'm_LeftFootStartX', 'm_RightFootStartX')))


def endpoint_values(samples):
    return [{'m_Start': float(a), 'm_Stop': float(b)} for a, b in zip(samples[0], samples[-1], strict=True)]


def world_root(tree):
    """Pelvis position relative to the member root at Move scale 1, float64 (frames, 3) X/Y/Z, or None.

    W = model root + Reference + Reference/Move + Hips_Position localPosition, each only where the clip animates it
    (the rig rest of the first three is the origin with identity rotation: rootChainRest of the 61 scanned suits).
    Dense and constant curves are read; None when the clip has no Hips_Position position lane, rotates the model root,
    Reference or Move (the sum would not be the pelvis), or keeps one of these lanes in the streamed section.
    A Move scale lane is ignored here (W is defined at Move scale 1); R1/R4 report it.
    """
    lanes = {(b['path'] & 0xFFFFFFFF, b['attribute']): first
             for b, first, _ in curve_layout(tree)[0] if b['typeID'] == TRANSFORM}
    if (HP, POSITION) not in lanes or any((p, a) in lanes for p in (ROOT, REFERENCE, MOVE) for a in (ROTATION, EULER)):
        return None
    curves = Curves(tree)
    columns = []
    for path in (ROOT, REFERENCE, MOVE, HP):
        if (path, POSITION) not in lanes:
            continue
        for k in range(3):
            col = curves.column(lanes[(path, POSITION)] + k)
            if col is None:
                return None
            columns.append((path, k, col.astype(np.float64)))
    lengths = {len(c) for *_, c in columns if len(c) != 1}
    if len(lengths) > 1:
        return None
    frames = lengths.pop() if lengths else (curves.frames if curves.dense is not None else 1)
    world = np.zeros((frames, 3), dtype=np.float64)
    for _, k, col in columns:
        world[:, k] += col if len(col) == frames else np.full(frames, col[0])
    return world


def world_travel_xz(tree):
    """Pelvis X/Z relative to the member root at Move scale 1 (world_root X/Z), float64 (frames, 2), or None."""
    world = world_root(tree)
    return None if world is None else world[:, [0, 2]]


def _constant_ratio(num, den, norm):
    """(median, p99 spread, samples) of num/den over frames whose source travel norm reaches 5 cm, or None."""
    mask = norm > RATIO_MIN_TRAVEL_M
    if not mask.any():
        return None
    d = den[mask]
    ratio = num[mask] / np.where(np.abs(d) > RATIO_MIN_COMPONENT_M, d, np.nan)
    ratio = ratio[np.isfinite(ratio)]
    if ratio.size < RATIO_MIN_SAMPLES:
        return None
    median = float(np.median(ratio))
    return median, float(np.percentile(np.abs(ratio - median), 99)), int(ratio.size)


def compare_root_motion(world, source, move_values):
    """Compare a clip's world root with the undivided source root motion it must equal (R5a).

    world: world_root(tree) (frames, 3).  source: (frames, 3) X/Y/Z or (frames, 2) X/Z pelvis positions relative to
    the member root at Move scale 1 (a reference pack's world_root, or the samples a converter baked from).
    Returns a dict: comparable, maxWorldDiffM (largest per-frame |W - S|, = the difference of the travel relative to
    REST), maxDiffFrame, framesOverTolerance, ratios, division (None or {form, factor, suitMove}), equal.
    """
    entry = {'comparable': False}
    if world is None:
        entry['reason'] = 'the clip has no evaluable world root (no dense/constant Move + Hips_Position position)'
        return entry
    world = np.asarray(world, dtype=np.float64)
    source = np.asarray(source, dtype=np.float64)
    if source.ndim != 2 or source.shape[1] not in (2, 3) or not np.isfinite(source).all():
        entry['reason'] = f'source samples are not finite (frames, 2|3) values (shape {source.shape})'
        return entry
    if source.shape[1] == 2:
        world = world[:, [0, 2]]
    if world.shape != source.shape:
        entry['reason'] = f'frame count differs: clip {world.shape[0]}, source {source.shape[0]}'
        return entry
    xz = [0, world.shape[1] - 1]
    rest = np.array([REST_X, REST_Z], dtype=np.float64)
    per_frame = np.sqrt(((world - source) ** 2).sum(axis=1))
    frame = int(np.argmax(per_frame))
    entry.update({'comparable': True, 'frames': int(world.shape[0]), 'axes': 'XYZ' if world.shape[1] == 3 else 'XZ',
                  'maxWorldDiffM': float(per_frame[frame]), 'maxDiffFrame': frame,
                  'framesOverTolerance': int((per_frame > TRAVEL_DIFF_M).sum()), 'toleranceM': TRAVEL_DIFF_M})
    travel_w, travel_s = world[:, xz] - rest, source[:, xz] - rest
    forms = {
        # a division on the Reference/Move lane (Hips_Position held at REST): W - REST = (S - REST) / d
        'travel relative to REST (X/Z)': _constant_ratio(travel_w, travel_s, np.hypot(travel_s[:, 0], travel_s[:, 1])),
        # a division of the whole pelvis X/Z (Move and Hips_Position together, or travel left on Hips_Position)
        'absolute X/Z': _constant_ratio(world[:, xz], source[:, xz], np.hypot(source[:, xz[0]], source[:, xz[1]])),
    }
    if world.shape[1] == 3:
        forms['absolute Y (pelvis height)'] = _constant_ratio(world[:, [1]], source[:, [1]], np.abs(source[:, 1]))
    entry['ratios'] = {form: (None if r is None else {'median': r[0], 'spreadP99': r[1], 'samples': r[2]})
                       for form, r in forms.items()}
    rel = forms['travel relative to REST (X/Z)']
    entry['medianRatio'] = None if rel is None else rel[0]          # pre-fix field names, rest-relative now
    entry['ratioSpreadP99'] = None if rel is None else rel[1]
    entry['equal'] = entry['maxWorldDiffM'] <= TRAVEL_DIFF_M
    entry['division'] = None
    if not entry['equal']:
        for form, r in forms.items():
            if r is not None and r[1] < RATIO_SPREAD_MAX and abs(r[0] - 1) > 1e-6:
                factor = 1 / r[0]
                entry['division'] = {'form': form, 'factor': factor,
                                     'suitMove': _matches_suit_value(factor, move_values, rel=2e-6)}
                break
    return entry


def _normalize_allow(allow):
    """{clip name or 'name#pathId': {'reason': str, 'maxDiffM': float or None}}; each entry needs a reason."""
    out = {}
    for key, value in (allow or {}).items():
        if isinstance(value, str):
            value = {'reason': value}
        require(isinstance(key, str) and key and isinstance(value, dict) and isinstance(value.get('reason'), str)
                and value['reason'].strip(), f'STOP: travel-difference allowlist entry {key!r} needs a clip name and '
                                             'a reason.')
        bound = value.get('maxDiffM')
        require(bound is None or (isinstance(bound, (int, float)) and bound > 0),
                f'STOP: allowlist entry {key!r} has a bad maxDiffM {bound!r}.')
        out[key] = {'reason': value['reason'].strip(), 'maxDiffM': bound}
    return out


def _allow_entry(allow, clip, path_id=None):
    for key in ((f'{clip}#{path_id}',) if path_id is not None else ()) + (clip,):
        if key in allow:
            return key, allow[key]
    return None, None


def _root_motion_findings(entry, where, against, allow_entry):
    """R5 violations for one compare_root_motion entry; sets entry['result']."""
    if not entry['comparable']:
        entry['result'] = f'cannot compare with the {against}: {entry["reason"]}'
        return [{'rule': 'R5', 'check': 'R5a-unproven', 'where': where,
                 'detail': entry['result'] + ': cannot prove the travel is undivided'}]
    if entry['equal']:
        entry['result'] = f'world travel equals the {against} (no division)'
        return []
    division = entry['division']
    if division:
        hit = division['suitMove']
        entry['result'] = (f'travel = {against} / {division["factor"]:.9f} on the {division["form"]}'
                           + (f' = suit Move {hit}' if hit else ''))
        return [{'rule': 'R5', 'check': 'R5a-ratio', 'where': where,
                 'detail': entry['result'] + ': baked from one character, wrong for any other (not allowlistable)'}]
    text = (f'world root differs from the {against} by {entry["maxWorldDiffM"]:.3e} m (frame {entry["maxDiffFrame"]}, '
            f'{entry["framesOverTolerance"]} of {entry["frames"]} frames over {TRAVEL_DIFF_M:g} m)')
    if allow_entry is not None and (allow_entry['maxDiffM'] is None or entry['maxWorldDiffM'] <= allow_entry['maxDiffM']):
        entry['result'] = text + f'; allowlisted: {allow_entry["reason"]}'
        entry['allowlisted'] = allow_entry
        return []
    entry['result'] = text + ('' if allow_entry is None else
                              f'; above the allowlist bound {allow_entry["maxDiffM"]} m')
    return [{'rule': 'R5', 'check': 'R5a-diff', 'where': where,
             'detail': entry['result'] + ' (not one constant ratio; not allowlisted)'}]


def root_motion_violations(tree, source, where, move_values=None, allow=None):
    """Reference-free R5a for converters: compare one clip's world root with the source root motion it was baked from.

    source: per clip frame, the pelvis position (X, Y, Z) or (X, Z) relative to the member root at Move scale 1 that
    the converter wrote the clip from (e.g. noesis sifac_anim_retarget._stage_position_curves hip_positions: the clip
    must give back exactly those).  Any frame more than 1e-6 m away fails, and so does any constant ratio != 1.
    allow: {clip name: reason} waives a non-ratio difference for that clip only.  Returns (violations, entry).
    """
    if move_values is None:
        move_values = load_data()['suitMoveValues']
    entry = compare_root_motion(world_root(tree), source, move_values)
    entry['clip'] = tree.get('m_Name')
    _, allow_entry = _allow_entry(_normalize_allow(allow), tree.get('m_Name'))
    return _root_motion_findings(entry, where, 'source root motion', allow_entry), entry


def travel_on_move(tree, rest=(REST_X, REST_Z)):
    """Edit one member body clip typetree in place. Returns a receipt."""
    rest_x, rest_z = f32(rest[0]), f32(rest[1])
    require(_neutral_root_motion(tree), 'STOP: the body clip carries root-motion summaries the edit would leave stale.')
    dense, lanes, order = _dense_lanes(tree)
    muscle = tree['m_MuscleClip']
    for attribute in (ROTATION, SCALE, EULER):
        require((MOVE, attribute) not in lanes,
                f'STOP: the clip animates Reference/Move {ATTR_NAME[attribute]}; not transformed.')
    require(not any(path in (REFERENCE, ROOT) for path, _ in lanes),
            'STOP: the clip animates Reference or the model root; not transformed.')
    require((HP, POSITION) in lanes, 'STOP: the clip has no Hips_Position position lane.')
    frames, curves = dense['m_FrameCount'], dense['m_CurveCount']
    samples = np.asarray(dense['m_SampleArray'], dtype=np.float32).reshape(frames, curves)
    require(np.isfinite(samples).all(), 'STOP: non-finite samples.')
    old_delta = deepcopy(muscle['m_ValueArrayDelta'])
    require(old_delta == endpoint_values(samples), 'STOP: m_ValueArrayDelta is not the first/last sample pair.')
    hp_index, hp, _ = lanes[(HP, POSITION)]
    had_move = (MOVE, POSITION) in lanes
    if had_move:
        _, mv, _ = lanes[(MOVE, POSITION)]
        move = samples[:, mv:mv + 3].copy()
    else:
        move = np.zeros((frames, 3), dtype=np.float32)
    hips = samples[:, hp:hp + 3]
    world = move[:, [0, 2]].astype(np.float64) + hips[:, [0, 2]].astype(np.float64)
    new_move = move.copy()
    new_move[:, 0] = (world[:, 0] - rest_x).astype(np.float32)
    new_move[:, 2] = (world[:, 1] - rest_z).astype(np.float32)
    new_hips = hips.copy()
    new_hips[:, 0] = np.float32(rest_x)
    new_hips[:, 2] = np.float32(rest_z)
    after = new_move[:, [0, 2]].astype(np.float64) + new_hips[:, [0, 2]].astype(np.float64)
    residual = float(np.abs(after - world).max())
    require(residual < EXACT_RESIDUAL_M, f'STOP: world travel changes by {residual} m.')

    if had_move:
        out = samples.copy()
        out[:, mv:mv + 3] = new_move
        out[:, hp:hp + 3] = new_hips
        old_to_new = {c: c for c in range(curves)}
        move_cols = [mv, mv + 2]
        added = 0
    else:
        out = np.concatenate([samples[:, :hp], new_move, samples[:, hp:]], axis=1)
        out[:, hp + 3:hp + 6] = new_hips
        old_to_new = {c: (c if c < hp else c + 3) for c in range(curves)}
        mv = hp
        hp = hp + 3
        move_cols = [mv, mv + 1, mv + 2]
        added = 3
        binding = {'path': MOVE, 'attribute': POSITION, 'script': {'m_FileID': 0, 'm_PathID': 0},
                   'typeID': TRANSFORM, 'customType': 0, 'isPPtrCurve': 0}
        tree['m_ClipBindingConstant']['genericBindings'].insert(hp_index, binding)
    hp_old = hp - added
    edited_old = {hp_old, hp_old + 2} | ({mv, mv + 2} if had_move else set())
    untouched = [c for c in range(curves) if c not in edited_old]
    require(np.array_equal(out[:, [old_to_new[c] for c in untouched]].view(np.uint32),
                           samples[:, untouched].view(np.uint32)),
            'The untouched curves are not bit-identical.')
    new_delta = endpoint_values(out)
    require(all(new_delta[old_to_new[c]] == old_delta[c] for c in untouched), 'Untouched endpoints changed.')
    dense['m_SampleArray'] = out.ravel().tolist()
    dense['m_CurveCount'] = curves + added
    muscle['m_ValueArrayDelta'] = new_delta
    if added:
        # Same per-curve cost as elichika member_prop_motion.append_prop_rotations / sifac_native_body_retarget
        # (_write_grid) and noesis sifac_anim_to_bundle.build_dense_clip: 4 bytes per frame + 8 bytes of endpoints.
        tree['m_MuscleClipSize'] += added * (frames * 4 + 8)
    reach = np.hypot(world[:, 0] - rest_x, world[:, 1] - rest_z)
    return {
        'clip': tree['m_Name'], 'frames': frames, 'curvesBefore': curves, 'curvesAfter': curves + added,
        'moveLane': 'existing' if had_move else f'inserted before Hips_Position (binding index {hp_index})',
        'rest': {'x': rest_x, 'z': rest_z, 'xBits': '%08x' % struct.unpack('<I', struct.pack('<f', rest_x))[0],
                 'zBits': '%08x' % struct.unpack('<I', struct.pack('<f', rest_z))[0]},
        'frame0HipsPositionXZ': [float(hips[0, 0]), float(hips[0, 2])],
        'sourceHipsPositionXRange': [float(hips[:, 0].min()), float(hips[:, 0].max())],
        'sourceHipsPositionZRange': [float(hips[:, 2].min()), float(hips[:, 2].max())],
        'moveXRange': [float(new_move[:, 0].min()), float(new_move[:, 0].max())],
        'moveYRange': [float(new_move[:, 1].min()), float(new_move[:, 1].max())],
        'moveZRange': [float(new_move[:, 2].min()), float(new_move[:, 2].max())],
        'maxReachM': float(reach.max()), 'worldResidualM': residual,
        'untouchedCurvesBitIdentical': len(untouched), 'hipsPositionYBitIdentical': True,
        'muscleClipSizeDelta': added * (frames * 4 + 8), 'division': None, 'suitValueUsed': None,
    }


def member_body_clips(objects):
    """AnimationClip objects that bind Hips rotation (member body clips)."""
    out = []
    for obj in objects:
        if obj.type.name != 'AnimationClip':
            continue
        tree = obj.read_typetree()
        keys = {(b['path'] & 0xFFFFFFFF, b['attribute']) for b in tree['m_ClipBindingConstant']['genericBindings']}
        if (HIPS, ROTATION) in keys or (HIPS, EULER) in keys or (HP, POSITION) in keys:
            out.append(obj)
    return out


def travel_on_move_bundle(plain, clip_name=None, rest=(REST_X, REST_Z)):
    """Apply travel_on_move to the member body clips of one plaintext UnityFS bundle. Returns (bytes, receipt)."""
    import UnityPy

    digest = sha256(plain).hexdigest()
    require(digest not in KNOWN_DIVIDED,
            f'STOP: input {digest[:16]} already carries a counter-scale ({KNOWN_DIVIDED.get(digest)}); '
            'start from its undivided predecessor.')
    require(plain.startswith(b'UnityFS\0'), 'Expected a plaintext UnityFS bundle.')
    require(UnityPy.load(plain).file.save(packer='original') == plain,
            'UnityPy does not re-save the input bundle byte for byte.')
    env = UnityPy.load(plain)
    assets = list(env.assets)
    require(len(assets) == 1, 'Expected one serialized file in the body bundle.')
    asset = assets[0]
    objs = asset.objects
    clips = [o for o in member_body_clips(objs.values()) if clip_name is None or o.read_typetree()['m_Name'] == clip_name]
    require(clips, 'No member body clip found.')
    others = {pid: o.get_raw_data() for pid, o in objs.items() if pid not in {c.path_id for c in clips}}
    before = {}
    receipts = []
    for obj in clips:
        tree = obj.read_typetree(check_read=True)
        before[obj.path_id] = (deepcopy(tree), world_root(tree))
        receipt = travel_on_move(tree, rest)
        obj.save_typetree(tree)
        receipts.append({'pathId': obj.path_id, **receipt})
    edited = asset.parent.save(packer='original')
    env2 = UnityPy.load(edited)
    require(env2.file.dataflags == UnityPy.load(plain).file.dataflags, 'The bundle compression flags changed.')
    asset2, = env2.assets
    objs2 = asset2.objects
    require(asset2.name == asset.name and objs2.keys() == objs.keys()
            and all(objs2[pid].get_raw_data() == raw for pid, raw in others.items()),
            'An object other than the member body clips changed.')
    for obj in clips:
        tree0, world0 = before[obj.path_id]
        tree2 = objs2[obj.path_id].read_typetree(check_read=True)
        world2 = world_root(tree2)
        require(world0 is not None and world2 is not None and float(np.abs(world2 - world0).max()) < EXACT_RESIDUAL_M,
                'The re-read clip does not keep the world travel.')
        # the converter form of the gate: the edited clip against the root motion of the clip it was made from
        violations = clip_violations(tree2, f'(edited) {tree2["m_Name"]}', load_data_targets(None),
                                     source_travel=world0)
        require(not violations, f'The edited clip fails the gate: {violations}')
        for key in tree0:
            if key not in ('m_MuscleClip', 'm_ClipBindingConstant', 'm_MuscleClipSize'):
                require(tree0[key] == tree2[key], f'Clip field {key} changed.')
        m0, m2 = tree0['m_MuscleClip'], tree2['m_MuscleClip']
        for key in m0:
            if key not in ('m_Clip', 'm_ValueArrayDelta'):
                require(m0[key] == m2[key], f'Muscle field {key} changed.')
    return edited, {'inputSha256': digest, 'sha256': sha256(edited).hexdigest(), 'bytes': len(edited),
                    'cab': asset.name, 'clips': receipts, 'otherObjectsByteIdentical': len(others),
                    'packer': 'original (input round trip byte-identical)'}


# --------------------------------------------------------------------------------------------- the gate

def keystream(n, k0=12345):
    """SIFAS asset XOR stream (same LCG as elichika live_install_core / othermv packlib)."""
    block = 1 << 16
    first = np.empty(block, dtype=np.uint64)
    x = k0
    for i in range(block):
        first[i] = x
        x = (0x343fd * x + 0x269ec3) & 0xFFFFFFFF
    a, c = 1, 0
    for _ in range(block):
        a, c = (0x343fd * a) & 0xFFFFFFFF, (0x343fd * c + 0x269ec3) & 0xFFFFFFFF
    out = np.empty(((n + block - 1) // block) * block, dtype=np.uint8)
    cur = first.copy()
    mask = np.uint64(0xFFFFFFFF)
    for j in range(0, len(out), block):
        out[j:j + block] = ((cur >> np.uint64(24)) & np.uint64(0xFF)).astype(np.uint8)
        cur = (cur * np.uint64(a) + np.uint64(c)) & mask
    return out[:n]


def pack_payloads(path):
    """{static name: plaintext UnityFS bytes} for every Unity payload of every target of a .sifasmv pack."""
    out = {}
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        for target, spec in manifest['targets'].items():
            for name, entry in spec['files'].items():
                if not name.startswith('static/') or name in out:
                    continue
                raw = archive.read('payload/' + entry['sha256'])
                require(sha256(raw).hexdigest() == entry['sha256'], f'{name}: payload hash mismatch.')
                plain = (np.frombuffer(raw, dtype=np.uint8) ^ keystream(len(raw))).tobytes()
                if plain.startswith(b'UnityFS\0'):
                    out[name] = plain
                elif raw.startswith(b'UnityFS\0'):
                    out[name] = raw
    return out


def _class_names(objs):
    scripts, names, trees = {}, {}, {}
    for pid, obj in objs.items():
        if obj.type.name == 'MonoScript':
            try:
                scripts[pid] = obj.read_typetree()['m_ClassName']
            except Exception:
                pass
    for pid, obj in objs.items():
        if obj.type.name != 'MonoBehaviour':
            names[pid] = obj.type.name
            continue
        try:
            tree = trees[pid] = obj.read_typetree()
        except Exception:
            names[pid] = None
            continue
        link = tree.get('m_Script', {})
        names[pid] = scripts.get(link.get('m_PathID')) if link.get('m_FileID') == 0 else None
    return names, trees


def load_data_targets(extra_suits):
    """Suit-driven (path, kind) set, member path hashes, native-animation allow set, suit Move values."""
    data = load_data()
    driven, member_paths = {}, set()
    suits = dict(data['suits'])
    suits.update(extra_suits or {})
    for label, suit in suits.items():
        member_paths.update(suit.get('memberPaths', []))
        for comp in suit.get('nodeScaling', []):
            for entry in comp['entries']:
                driven.setdefault((crc32(entry['path'].encode()), entry['kind']), set()).add((entry['path'], label))
    native = set()
    for table in data['stockBindingTables'].values():
        for path, kind in table['bindings']:
            if kind in ('position', 'rotation', 'euler'):
                native.add((crc32(path.encode()), kind))
    member_paths.update(p for p, _ in (tuple(x) for t in data['stockBindingTables'].values() for x in t['bindings'])
                        if p.startswith('Reference'))
    member_paths.update({REFERENCE_PATH, MOVE_PATH, HP_PATH, HIPS_PATH})
    path_names = {crc32(p.encode()): p for p in member_paths}
    return {'driven': driven, 'native': native, 'memberHashes': set(path_names), 'pathNames': path_names,
            'moveValues': data['suitMoveValues']}


def _kind(attribute):
    return {POSITION: 'position', ROTATION: 'rotation', EULER: 'rotation', SCALE: 'scale'}.get(attribute)


def _matches_suit_value(ratio, values, rel=4e-7):
    return [v for v in values if abs(ratio - v) <= rel * v]


def clip_violations(tree, where, targets, source_travel=None, allow=None, require_proof=False):
    """R1, R2, R3, the Move-scale part of R4 and R5b for one AnimationClip typetree.

    source_travel: the source root motion this member body clip was baked from (see root_motion_violations): adds
    the reference-free R5a (any constant ratio, or any frame more than 1e-6 m off, fails; allow = {clip: reason}
    waives a non-ratio difference).  require_proof: a member body clip without source_travel fails (R5a unproven).
    """
    out = []
    bindings = tree['m_ClipBindingConstant']['genericBindings']
    keys = [(b['path'] & 0xFFFFFFFF, b['attribute'], b['typeID']) for b in bindings]
    member = any(t == TRANSFORM and p in (HIPS, HP, MOVE) for p, _, t in keys)
    body = any(t == TRANSFORM and p == HIPS and a in (ROTATION, EULER) for p, a, t in keys) \
        or any(t == TRANSFORM and p == HP for p, _, t in keys)
    names = targets['pathNames']
    for path, attribute, type_id in keys:
        label = names.get(path, f'0x{path:08x}')
        if type_id == TRANSFORM and attribute == SCALE and (path in targets['memberHashes'] or member):
            out.append({'rule': 'R1', 'where': where, 'detail': f'scale binding on member node {label}'})
        if type_id == TRANSFORM and path == MOVE and attribute == SCALE:
            out.append({'rule': 'R4', 'where': where, 'detail': 'clip binds Reference/Move scale (pins Move)'})
        kind = _kind(attribute) if type_id == TRANSFORM else None
        if kind and (path, kind) in targets['driven']:
            native_kinds = {'position'} if kind == 'position' else ({'rotation', 'euler'} if kind == 'rotation' else set())
            if not any((path, k) in targets['native'] for k in native_kinds):
                suits = sorted({s for _, s in targets['driven'][(path, kind)]})
                out.append({'rule': 'R3', 'where': where,
                            'detail': f'{ATTR_NAME[attribute]} curve on suit-driven {label} ({kind} set by '
                                      f'{len(suits)} suit(s), e.g. {suits[:3]}) and not a native animation lane'})
        if member and type_id == 114:
            out.append({'rule': 'R3', 'where': where, 'detail': f'MonoBehaviour curve in a member clip on {label}'})
    if body:
        layout, _ = curve_layout(tree)
        curves = Curves(tree)
        for binding, first, _ in layout:
            if binding['typeID'] != TRANSFORM or (binding['path'] & 0xFFFFFFFF) != HP or binding['attribute'] != POSITION:
                continue
            for axis, offset, rest in (('X', 0, REST_X), ('Z', 2, REST_Z)):
                same, value = curves.constant_value(first + offset)
                if not same:
                    col = curves.column(first + offset)
                    rng = [float(col.min()), float(col.max())] if col is not None else 'streamed'
                    out.append({'rule': 'R2', 'where': where,
                                'detail': f'Hips_Position {axis} is not constant (range {rng}); travel scales with Move'})
                elif min(abs(value - c) for c in STOCK_HP_CONSTANTS[axis]) > REST_TOLERANCE_M:
                    # constant, so no travel on it; still only a stock layout value is accepted (R2b), and REST / a
                    # suit Move value is a baked counter-scale (R5b)
                    hit = _matches_suit_value(rest / value, targets['moveValues']) if value and rest else []
                    out.append({'rule': 'R5' if hit else 'R2', 'where': where,
                                'detail': f'Hips_Position {axis} constant {value!r} is not a stock layout value '
                                          f'{list(STOCK_HP_CONSTANTS[axis])}'
                                          + (f' (= rest / suit Move {hit})' if hit else '')})
    if body and source_travel is not None:
        found, _ = root_motion_violations(tree, source_travel, where, targets['moveValues'], allow)
        out.extend(found)
    elif body and require_proof:
        out.append({'rule': 'R5', 'check': 'R5a-unproven', 'where': where,
                    'detail': 'no source root motion given: cannot prove the travel is undivided'})
    return out


def _tracks(names, trees):
    tracks = {pid: t for pid, t in trees.items() if {'m_Muted', 'm_Clips', 'm_Parent', 'm_Children'} <= t.keys()}
    roots = [pid for pid, n in names.items() if n == 'TimelineAsset']
    if not roots:
        roots = [pid for pid, t in trees.items() if 'm_Tracks' in t and 'm_DurationMode' in t]
    reachable = {}
    for root in roots:
        todo = [(link['m_PathID'], False) for link in trees[root]['m_Tracks'] if link['m_FileID'] == 0]
        while todo:
            pid, muted = todo.pop()
            if pid not in tracks or pid in reachable:
                continue
            muted = muted or bool(tracks[pid]['m_Muted'])
            reachable[pid] = muted
            todo.extend((link['m_PathID'], muted) for link in tracks[pid]['m_Children'] if link['m_FileID'] == 0)
    return tracks, reachable


def bundle_violations(name, plain, targets):
    import UnityPy

    out, info = [], []
    env = UnityPy.load(plain)
    objs = {}
    for asset in env.assets:
        objs.update(asset.objects)
    for obj in objs.values():
        if obj.type.name == 'AnimationClip':
            tree = obj.read_typetree()
            out.extend(clip_violations(tree, f'{name} clip {tree["m_Name"]!r} ({obj.path_id})', targets))
    if b'LiveMemberScaling' not in plain and not any(o.type.name == 'MonoBehaviour' for o in objs.values()):
        return out, info
    names, trees = _class_names(objs)
    tracks, reachable = _tracks(names, trees)
    for pid, tree in tracks.items():
        cls = names.get(pid)
        is_scaling = cls == 'LiveMemberScalingTrack' or (cls is None and any(
            names.get(c['m_Asset']['m_PathID']) == 'LiveMemberScalingClip' or
            set(trees.get(c['m_Asset']['m_PathID'], {}).keys()) >= {'intensity'} for c in tree['m_Clips']))
        if not is_scaling:
            continue
        compiled = pid in reachable and not reachable[pid]
        intensities = [trees.get(c['m_Asset']['m_PathID'], {}).get('intensity') for c in tree['m_Clips']]
        state = {'where': f'{name} track {tree["m_Name"]!r} ({pid})', 'compiled': compiled,
                 'reachable': pid in reachable, 'muted': bool(tree['m_Muted']), 'clips': len(tree['m_Clips']),
                 'intensities': intensities,
                 'spans': [[c['m_Start'], c['m_Duration']] for c in tree['m_Clips']]}
        info.append({'LiveMemberScalingTrack': state})
        if compiled and any(i is None or i != 0 for i in intensities):
            out.append({'rule': 'R4', 'where': state['where'],
                        'detail': f'compiled LiveMemberScalingTrack with {len(tree["m_Clips"])} clip(s), intensity '
                                  f'{intensities}, spans {state["spans"]}: ApplyHeightScale(1 - intensity*weight) '
                                  'pins Move toward its origin'})
    return out, info


def suits_in_pack(payloads):
    """NodeScaling entries and member paths of suit prefabs shipped inside the pack (for R3)."""
    import UnityPy

    found = {}
    for name, plain in payloads.items():
        if b'scaleValues' not in plain and b'LiveCoreMemberNodeScaling' not in plain:
            env = UnityPy.load(plain)
            if not any(o.type.name == 'MonoBehaviour' for o in env.objects):
                continue
        env = UnityPy.load(plain)
        objs = {}
        for asset in env.assets:
            objs.update(asset.objects)
        trees = {}
        for pid, obj in objs.items():
            if obj.type.name == 'MonoBehaviour':
                try:
                    tree = obj.read_typetree()
                except Exception:
                    continue
                if {'scaleValues', 'positionValues', 'rotationValues'} <= tree.keys():
                    trees[pid] = tree
        if not trees:
            continue
        gos = {pid: o.read_typetree()['m_Name'] for pid, o in objs.items() if o.type.name == 'GameObject'}
        tfs = {pid: o.read_typetree() for pid, o in objs.items() if o.type.name == 'Transform'}

        def rel(pid):
            parts = []
            while tfs[pid]['m_Father']['m_PathID'] in tfs:
                parts.append(gos[tfs[pid]['m_GameObject']['m_PathID']])
                pid = tfs[pid]['m_Father']['m_PathID']
            return '/'.join(reversed(parts))

        comps = []
        for tree in trees.values():
            entries = [{'kind': k2, 'path': rel(e['target']['m_PathID'])}
                       for k1, k2 in (('scaleValues', 'scale'), ('positionValues', 'position'),
                                      ('rotationValues', 'rotation')) for e in tree[k1] if e['target']['m_PathID'] in tfs]
            comps.append({'targetName': tree.get('targetName'), 'entries': entries})
        found['pack:' + name] = {'nodeScaling': comps, 'memberPaths': sorted({rel(p) for p in tfs} - {''})}
    return found


def body_roots(payloads):
    """{(clip name, pathId): (payload name, world_root (frames, 3) or None)} for the member body clips of a pack."""
    import UnityPy

    out = {}
    for name, plain in payloads.items():
        env = UnityPy.load(plain)
        for obj in member_body_clips(list(env.objects)):
            tree = obj.read_typetree()
            out[(tree['m_Name'], obj.path_id)] = (name, world_root(tree))
    return out


def body_travels(payloads):
    """{(clip name, pathId): (payload name, world X/Z (frames, 2) or None)} (pre-fix interface)."""
    return {key: (name, None if world is None else world[:, [0, 2]]) for key, (name, world) in body_roots(payloads).items()}


_REFERENCE_CACHE = {}


def _pack_roots(path):
    """body_roots of a reference pack, cached by the file's sha256 (a reference is re-read for every candidate)."""
    digest = sha256(Path(path).read_bytes()).hexdigest()
    if digest not in _REFERENCE_CACHE:
        _REFERENCE_CACHE.clear()
        _REFERENCE_CACHE[digest] = body_roots(pack_payloads(path))
    return digest, _REFERENCE_CACHE[digest]


def load_source_travel(path):
    """--source-travel JSON {"clips": {name: [[x, y, z] or [x, z], ...]}} -> {name: float64 array}."""
    data = json.loads(Path(path).read_text())
    clips = data.get('clips') if isinstance(data, dict) else None
    require(isinstance(clips, dict) and clips, 'STOP: --source-travel needs {"clips": {"<clip name>": samples}}.')
    out = {}
    for name, samples in clips.items():
        array = np.asarray(samples, dtype=np.float64)
        require(array.ndim == 2 and array.shape[1] in (2, 3) and len(array) >= 2 and np.isfinite(array).all(),
                f'STOP: source travel for {name!r} is not finite (frames >= 2, 2|3) samples.')
        out[name] = array
    return out


def _reference_match(ref, clip, pid):
    """The reference clip to compare with: same name and pathId, else the one clip of that name, else all of them."""
    same = [(p, v) for (c, p), v in ref.items() if c == clip and p == pid]
    return same or [(p, v) for (c, p), v in ref.items() if c == clip]


def gate(pack, reference=None, source_travel=None, allow=None, require_proof=False):
    """Return (violations, info) for one pack.

    reference: the undivided source pack for R5a; source_travel: {clip name: source root motion samples} for R5a
    without a reference pack (see load_source_travel); allow: {clip name or 'name#pathId': reason or
    {'reason', 'maxDiffM'}} waives a non-ratio R5a difference for that clip; require_proof: with neither a
    reference nor source samples, every member body clip fails R5a (unproven).
    """
    payloads = pack_payloads(pack)
    shipped = suits_in_pack(payloads)
    targets = load_data_targets(shipped)
    allow = _normalize_allow(allow)
    sources = {name: np.asarray(v, dtype=np.float64) for name, v in (source_travel or {}).items()}
    violations, info = [], {'pack': str(pack), 'sha256': sha256(Path(pack).read_bytes()).hexdigest(),
                            'payloads': len(payloads), 'shippedSuits': sorted(shipped), 'tracks': [], 'R5a': None}
    for name in sorted(payloads):
        v, i = bundle_violations(name, payloads[name], targets)
        violations.extend(v)
        info['tracks'].extend(i)
    mine = sorted(body_roots(payloads).items(), key=lambda kv: (kv[0][0], kv[0][1]))
    info['bodyClips'] = []
    for (clip, pid), (name, world) in mine:
        entry = {'clip': clip, 'pathId': pid, 'payload': name}
        if world is not None:
            entry['worldTravelXRange'] = [float(world[:, 0].min()), float(world[:, 0].max())]
            entry['worldTravelZRange'] = [float(world[:, 2].min()), float(world[:, 2].max())]
        info['bodyClips'].append(entry)
    if reference is None and not sources:
        info['R5a'] = 'not evaluated: no --reference (undivided source pack) or --source-travel given'
        if require_proof:
            for (clip, pid), (name, _) in mine:
                violations.append({'rule': 'R5', 'check': 'R5a-unproven', 'where': f'{name} clip {clip!r}',
                                   'detail': 'no reference pack or source root motion: cannot prove the travel is '
                                             'undivided (--require-proof)'})
        return violations, info
    ref = {}
    if reference is not None:
        digest, ref = _pack_roots(reference)
        info['reference'] = {'pack': str(reference), 'sha256': digest}
    results, used = [], set()
    for (clip, pid), (name, world) in mine:
        where = f'{name} clip {clip!r}'
        key, allow_entry = _allow_entry(allow, clip, pid)
        if key:
            used.add(key)
        proofs = []
        if reference is not None:
            match = _reference_match(ref, clip, pid)
            if len(match) > 1:          # several same-name clips: the closest one is the comparison
                match = sorted(match, key=lambda m: compare_root_motion(world, m[1][1], targets['moveValues'])
                               .get('maxWorldDiffM', np.inf))[:1]
            if match:
                proofs.append(('reference', match[0][0], match[0][1][1]))
        if clip in sources:
            proofs.append(('source root motion', None, sources[clip]))
        if not proofs:
            against = 'reference' if reference is not None else 'source root motion'
            results.append({'clip': clip, 'pathId': pid, 'comparable': False,
                            'result': f'no comparable {against} clip'})
            violations.append({'rule': 'R5', 'check': 'R5a-unproven', 'where': where,
                               'detail': f'no comparable {against} clip: cannot prove the travel is undivided'})
            continue
        for against, ref_pid, source in proofs:
            if source is None:
                entry = {'comparable': False, 'reason': 'the reference clip has no evaluable world root'}
            else:
                entry = compare_root_motion(world, source, targets['moveValues'])
            entry.update({'clip': clip, 'pathId': pid, 'against': against})
            if ref_pid is not None:
                entry['referencePathId'] = ref_pid
            if 'maxWorldDiffM' in entry:
                entry['maxWorldDiffVsReferenceM'] = entry['maxWorldDiffM']      # pre-fix field name
            violations.extend(_root_motion_findings(entry, where, against, allow_entry))
            results.append(entry)
    info['R5a'] = results
    info['allowlistUnused'] = sorted(set(allow) - used)
    info['sourceTravelUnused'] = sorted(set(sources) - {clip for (clip, _), _ in mine})
    info['referenceClipsNotInPack'] = sorted({c for c, _ in ref} - {clip for (clip, _), _ in mine})
    return violations, info


# ------------------------------------------------------------------------------------- publish (builders)

def staging_path(delivery):
    """Where a builder writes a pack before the gate: the delivery directory (atomic rename), a name no *.sifasmv
    glob matches."""
    delivery = Path(delivery)
    return delivery.with_name(delivery.name + '.ungated')


def failed_path(delivery):
    delivery = Path(delivery)
    return delivery.with_name(delivery.name + '.gate-failed')


def _file_sha256(path):
    digest = sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def publish(staged, delivery, reference=None, source_travel=None, allow=None, require_proof=False, json_out=None):
    """Gate the staged pack; only if it passes, rename it to the delivery name.  Returns (violations, info).

    On a violation the staged pack is renamed to failed_path(delivery) and the delivery name is not written; if the
    gate itself stops (an unreadable pack), the staged file stays under its staging name.  The bytes that are renamed
    are the bytes that were gated (sha256 before and after the gate).  Builders: write to staging_path(delivery), call
    publish(), and stop on violations (the CLI exits 1).
    """
    staged, delivery = Path(staged), Path(delivery)
    require(staged.is_file(), f'STOP: no staged pack at {staged}.')
    require(staged.resolve() != delivery.resolve(),
            'STOP: the staged pack is already under the delivery name; write it to staging_path(delivery).')
    require(staged.resolve().parent == delivery.resolve().parent,
            'STOP: the staged pack must be in the delivery directory (atomic rename).')
    require(delivery.suffix == '.sifasmv' and staged.suffix != '.sifasmv',
            'STOP: the delivery name must end in .sifasmv and the staging name must not.')
    before = _file_sha256(staged)
    violations, info = gate(staged, reference=reference, source_travel=source_travel, allow=allow,
                            require_proof=require_proof)
    require(_file_sha256(staged) == before, 'STOP: the staged pack changed while it was gated.')
    record = {'staged': str(staged), 'sha256': before, 'delivery': str(delivery)}
    if violations:
        failed = failed_path(delivery)
        os.replace(staged, failed)
        record.update({'published': False, 'movedTo': str(failed),
                       'olderFileAtDelivery': delivery.exists()})
    else:
        os.replace(staged, delivery)
        record.update({'published': True, 'movedTo': str(delivery)})
    info['publish'] = record
    if json_out:
        Path(json_out).write_text(json.dumps({'pass': not violations, 'violations': violations, 'info': info},
                                             indent=1, default=str) + '\n')
    return violations, info


# ------------------------------------------------------------------------------------------------------ CLI

def _allow_arguments(values):
    allow = {}
    for value in values or []:
        clip, sep, reason = value.partition('=')
        require(sep and clip and reason.strip(), f'STOP: --allow-travel-diff {value!r}: use CLIP=REASON.')
        allow[clip] = reason
    return allow


def main(argv=None):
    parser = ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    g = sub.add_parser('gate')
    g.add_argument('pack')
    p = sub.add_parser('publish')
    p.add_argument('staged')
    p.add_argument('delivery')
    for q in (g, p):
        q.add_argument('--reference')
        q.add_argument('--source-travel')
        q.add_argument('--allow-travel-diff', action='append', metavar='CLIP=REASON')
        q.add_argument('--require-proof', action='store_true')
        q.add_argument('--json')
    t = sub.add_parser('transform')
    t.add_argument('input')
    t.add_argument('output')
    t.add_argument('--receipt')
    args = parser.parse_args(argv)
    if args.command in ('gate', 'publish'):
        options = {'reference': args.reference, 'allow': _allow_arguments(args.allow_travel_diff),
                   'source_travel': load_source_travel(args.source_travel) if args.source_travel else None,
                   'require_proof': args.require_proof}
        if args.command == 'gate':
            violations, info = gate(args.pack, **options)
            if args.json:
                Path(args.json).write_text(json.dumps({'pass': not violations, 'violations': violations, 'info': info},
                                                      indent=1, default=str) + '\n')
            summary = {'pack': args.pack}
        else:
            violations, info = publish(args.staged, args.delivery, json_out=args.json, **options)
            summary = {'staged': args.staged, 'publish': info['publish']}
        summary.update({'pass': not violations,
                        'R5a': info['R5a'] if isinstance(info['R5a'], str) else [
                            f"{r['clip']} vs {r.get('against', 'reference')}: {r['result']}" for r in info['R5a']],
                        'violations': [f"{v['rule']} {v['where']}: {v['detail']}" for v in violations]})
        print(json.dumps(summary, indent=1, ensure_ascii=False, default=str))
        return 0 if not violations else 1
    plain = Path(args.input).read_bytes()
    edited, receipt = travel_on_move_bundle(plain)
    Path(args.output).write_bytes(edited)
    if args.receipt:
        Path(args.receipt).write_text(json.dumps(receipt, indent=1) + '\n')
    print(json.dumps({k: receipt[k] for k in ('inputSha256', 'sha256', 'bytes')}, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
