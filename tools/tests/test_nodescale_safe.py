"""Tests for the vendored nodescale_safe.py (gate ce8a6d65): synthetic clips and packs only.

The same tests as the gate's own suite, without the real-pack class (that one needs the delivered packs).
"""
from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import zipfile
from zlib import crc32

import numpy as np

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import nodescale_safe as ns  # noqa: E402

BREAST_OFFSET_RIBBON = 'Reference/Move/Hips_Position/Hips/Spine/Spine1/Spine2/Breast_Offset/LeftRibbonA_Root_Dyna'
HIPS_SIZE = 'Reference/Move/Hips_Position/Hips/HipsSize'
HEAD = 'Reference/Move/Hips_Position/Hips/Spine/Spine1/Spine2/Neck/Head'
IDENTITY = {'t': {'x': 0.0, 'y': 0.0, 'z': 0.0}, 'q': {'x': 0.0, 'y': 0.0, 'z': 0.0, 'w': 1.0},
            's': {'x': 1.0, 'y': 1.0, 'z': 1.0}}
ZERO = {'x': 0.0, 'y': 0.0, 'z': 0.0}


def binding(path, attribute, type_id=4):
    return {'path': crc32(path.encode()), 'attribute': attribute, 'script': {'m_FileID': 0, 'm_PathID': 0},
            'typeID': type_id, 'customType': 0, 'isPPtrCurve': 0}


def clip(lanes, frames=120, name='synthetic'):
    """lanes: [(path, attribute, (frames, width) array)] -> a pure dense AnimationClip typetree."""
    cols = np.concatenate([np.asarray(v, dtype=np.float32) for _, _, v in lanes], axis=1)
    curves = cols.shape[1]
    return {
        'm_Name': name, 'm_Legacy': False, 'm_Compressed': False, 'm_SampleRate': 60.0,
        'm_Bounds': {'m_Center': dict(ZERO), 'm_Extent': dict(ZERO)}, 'm_HasGenericRootTransform': False,
        'm_HasMotionFloatCurves': False, 'm_MuscleClipSize': curves * (frames * 4 + 8) + 8192,
        'm_MuscleClip': {
            'm_StartX': deepcopy(IDENTITY), 'm_StopX': deepcopy(IDENTITY), 'm_LeftFootStartX': deepcopy(IDENTITY),
            'm_RightFootStartX': deepcopy(IDENTITY), 'm_AverageSpeed': dict(ZERO), 'm_AverageAngularSpeed': 0.0,
            'm_StartTime': 0.0, 'm_StopTime': (frames - 1) / 60, 'm_IndexArray': [-1] * 200,
            'm_ValueArrayDelta': ns.endpoint_values(cols), 'm_ValueArrayReferencePose': [],
            'm_Clip': {'data': {'m_StreamedClip': {'data': [], 'curveCount': 0},
                                'm_DenseClip': {'m_FrameCount': frames, 'm_CurveCount': curves, 'm_SampleRate': 60.0,
                                                'm_BeginTime': 0.0, 'm_SampleArray': cols.ravel().tolist()},
                                'm_ConstantClip': {'data': []}}}},
        'm_ClipBindingConstant': {'genericBindings': [binding(p, a) for p, a, _ in lanes], 'pptrCurveMapping': []},
    }


def travel(frames=120):
    t = np.linspace(0, 1, frames)
    hp = np.stack([1.7 * np.sin(5 * t), 0.896229 + 0.05 * np.cos(9 * t), ns.REST_Z - 2.4 * t], axis=1)
    hp[0, 0], hp[0, 2] = 0.0, ns.REST_Z
    q = np.stack([np.zeros(frames), np.sin(t), np.zeros(frames), np.cos(t)], axis=1)
    return hp.astype(np.float32), q.astype(np.float32)


def dense(tree):
    d = tree['m_MuscleClip']['m_Clip']['data']['m_DenseClip']
    return np.asarray(d['m_SampleArray'], dtype=np.float32).reshape(d['m_FrameCount'], d['m_CurveCount'])


class TransformTest(unittest.TestCase):
    def test_inserts_move_lane_and_keeps_world_travel(self):
        hp, q = travel()
        tree = clip([(ns.HP_PATH, 1, hp), (ns.HIPS_PATH, 2, q)])
        before = ns.world_travel_xz(tree)
        size = tree['m_MuscleClipSize']
        receipt = ns.travel_on_move(tree)
        out = dense(tree)
        keys = [(b['path'], b['attribute']) for b in tree['m_ClipBindingConstant']['genericBindings']]
        self.assertEqual(keys[:2], [(ns.MOVE, 1), (ns.HP, 1)])          # the stock / Susume order
        self.assertTrue(np.all(out[:, 1] == 0))                          # Move Y = 0
        self.assertTrue(np.all(out[:, 3].view(np.uint32) == np.float32(ns.REST_X).view(np.uint32)))
        self.assertTrue(np.all(out[:, 5] == np.float32(ns.REST_Z)))
        self.assertTrue(np.array_equal(out[:, 4].view(np.uint32), hp[:, 1].view(np.uint32)))   # Y bit-identical
        self.assertTrue(np.array_equal(out[:, 6:10].view(np.uint32), q.view(np.uint32)))       # rotations
        self.assertLess(float(np.abs(ns.world_travel_xz(tree) - before).max()), 1e-6)
        self.assertEqual(tree['m_MuscleClipSize'] - size, 3 * (120 * 4 + 8))
        self.assertEqual(tree['m_MuscleClip']['m_ValueArrayDelta'], ns.endpoint_values(out))
        self.assertIsNone(receipt['division'])
        self.assertEqual(ns.clip_violations(tree, 't', ns.load_data_targets(None)), [])

    def test_travel_is_independent_of_move_scale(self):
        hp, q = travel()
        tree = clip([(ns.HP_PATH, 1, hp), (ns.HIPS_PATH, 2, q)])
        source = ns.world_travel_xz(tree)
        ns.travel_on_move(tree)
        out = dense(tree).astype(np.float64)
        for s in (0.927, 0.963, 1.0, 1.015, 1.059):
            world = out[:, [0, 2]] + s * out[:, [3, 5]]                    # Move pos + Move scale * Hips_Position
            # only the 4 mm pelvis rest offset scales, as in stock SIFAS motion
            self.assertLess(float(np.abs(world - source).max()), abs(s - 1) * ns.REST_Z + 1e-6)

    def test_adds_to_existing_move_lane(self):
        hp, q = travel()
        move = np.zeros((120, 3), dtype=np.float32)
        move[:, 0] = 0.25
        move[:, 2] = -0.5
        tree = clip([(ns.MOVE_PATH, 1, move), (ns.HP_PATH, 1, hp), (ns.HIPS_PATH, 2, q)])
        before = ns.world_travel_xz(tree)
        curves = tree['m_MuscleClip']['m_Clip']['data']['m_DenseClip']['m_CurveCount']
        ns.travel_on_move(tree)
        self.assertEqual(tree['m_MuscleClip']['m_Clip']['data']['m_DenseClip']['m_CurveCount'], curves)
        self.assertLess(float(np.abs(ns.world_travel_xz(tree) - before).max()), 1e-6)

    def test_stops(self):
        hp, q = travel()
        cases = {
            'Move rotation': [(ns.MOVE_PATH, 2, q), (ns.HP_PATH, 1, hp)],
            'Move scale': [(ns.MOVE_PATH, 3, np.ones((120, 3))), (ns.HP_PATH, 1, hp)],
            'Move euler': [(ns.MOVE_PATH, 4, np.zeros((120, 3))), (ns.HP_PATH, 1, hp)],
            'Reference': [(ns.REFERENCE_PATH, 1, np.zeros((120, 3))), (ns.HP_PATH, 1, hp)],
            'no Hips_Position': [(ns.HIPS_PATH, 2, q)],
        }
        for label, lanes in cases.items():
            with self.subTest(label), self.assertRaises(ns.Stop):
                ns.travel_on_move(clip(lanes))
        tree = clip([(ns.HP_PATH, 1, hp), (ns.HIPS_PATH, 2, q)])
        tree['m_HasGenericRootTransform'] = True
        with self.assertRaises(ns.Stop):
            ns.travel_on_move(tree)
        tree = clip([(ns.HP_PATH, 1, hp), (ns.HIPS_PATH, 2, q)])
        tree['m_MuscleClip']['m_Clip']['data']['m_StreamedClip']['curveCount'] = 1
        with self.assertRaises(ns.Stop):
            ns.travel_on_move(tree)

    def test_refuses_known_divided_input(self):
        r17 = Path(os.environ.get('NODESCALE_R17_BODY', '/nonexistent'))
        if not r17.is_file():
            self.skipTest('set NODESCALE_R17_BODY=the Daring R17 body plaintext bundle (19430e92)')
        with self.assertRaisesRegex(ns.Stop, 'counter-scale'):
            ns.travel_on_move_bundle(r17.read_bytes())


class GateClipTest(unittest.TestCase):
    targets = None

    @classmethod
    def setUpClass(cls):
        cls.targets = ns.load_data_targets(None)

    def rules(self, lanes):
        return sorted({v['rule'] for v in ns.clip_violations(clip(lanes), 't', self.targets)})

    def test_rules(self):
        hp, q = travel()
        const = np.tile(np.array([ns.REST_X, 0.9, ns.REST_Z], dtype=np.float32), (120, 1))
        divided = const.copy()
        divided[:, 2] = np.float32(ns.REST_Z / 0.9629999995231628)
        ones = np.ones((120, 3), dtype=np.float32)
        self.assertEqual(self.rules([(ns.HP_PATH, 1, const), (ns.HIPS_PATH, 2, q)]), [])
        self.assertEqual(self.rules([(ns.HP_PATH, 1, hp), (ns.HIPS_PATH, 2, q)]), ['R2'])
        self.assertEqual(self.rules([(ns.HP_PATH, 1, divided), (ns.HIPS_PATH, 2, q)]), ['R5'])
        self.assertEqual(self.rules([(ns.HP_PATH, 1, const), (ns.HIPS_PATH, 2, q), (HEAD, 3, ones)]), ['R1', 'R3'])
        self.assertEqual(self.rules([(ns.HP_PATH, 1, const), (ns.HIPS_PATH, 2, q), (ns.MOVE_PATH, 3, ones)]),
                         ['R1', 'R3', 'R4'])
        self.assertEqual(self.rules([(ns.HP_PATH, 1, const), (ns.HIPS_PATH, 2, q), (HIPS_SIZE, 3, ones)]), ['R1', 'R3'])
        self.assertEqual(self.rules([(ns.HP_PATH, 1, const), (ns.HIPS_PATH, 2, q), (BREAST_OFFSET_RIBBON, 2, q)]), ['R3'])
        # Head rotation is a native animation lane (stock clips animate it); suits only scale Head.
        self.assertEqual(self.rules([(ns.HP_PATH, 1, const), (ns.HIPS_PATH, 2, q), (HEAD, 2, q)]), [])

    def test_streamed_constant_decoder(self):
        def frame(time, keys):
            out = struct.pack('<fI', time, len(keys))
            for k in keys:
                out += struct.pack('<i4f', *k)
            return out
        raw = frame(-1e30, [(0, 0, 0, 0, 0.5), (1, 0, 0, 0, 1.0)]) + frame(0.5, [(0, 0, 0, 0, 0.5), (1, 0, 0.2, 0, 1.0)])
        words = list(struct.unpack(f'<{len(raw) // 4}I', raw))
        keys = ns._streamed_keys(words)
        self.assertEqual(len(keys[0]), 2)
        tree = clip([(ns.HIPS_PATH, 2, travel()[1])])
        tree['m_MuscleClip']['m_Clip']['data']['m_StreamedClip'] = {'data': words, 'curveCount': 2}
        curves = ns.Curves(tree)
        self.assertEqual(curves.constant_value(0), (True, 0.5))
        self.assertEqual(curves.constant_value(1)[0], False)

    def test_r2b_accepts_the_stock_constant_layouts(self):
        """Stock body clips hold Hips_Position X -0 and Z REST, or Z 0 (stock10015 body Ih / -a): no travel on it."""
        q = travel()[1]
        def lane(x, z):
            return np.tile(np.array([x, 0.9, z], dtype=np.float32), (120, 1))
        self.assertEqual(self.rules([(ns.HP_PATH, 1, lane(-0.0, 0.0)), (ns.HIPS_PATH, 2, q)]), [])       # Ih layout
        self.assertEqual(self.rules([(ns.HP_PATH, 1, lane(0.0, ns.REST_Z)), (ns.HIPS_PATH, 2, q)]), [])  # +0 == -0
        self.assertEqual(self.rules([(ns.HP_PATH, 1, lane(-0.0, 0.00408)), (ns.HIPS_PATH, 2, q)]), [])   # UGp 0.00408
        self.assertEqual(self.rules([(ns.HP_PATH, 1, lane(-0.0, 0.1)), (ns.HIPS_PATH, 2, q)]), ['R2'])
        self.assertEqual(self.rules([(ns.HP_PATH, 1, lane(0.002, ns.REST_Z)), (ns.HIPS_PATH, 2, q)]), ['R2'])
        self.assertEqual(self.rules([(ns.HP_PATH, 1, lane(-0.0, 2e-5)), (ns.HIPS_PATH, 2, q)]), ['R2'])
        # a constant Z = 0 does not hide travel: a moving Z is still R2
        moving = lane(-0.0, 0.0)
        moving[:, 2] = np.linspace(0, 1, 120)
        self.assertEqual(self.rules([(ns.HP_PATH, 1, moving), (ns.HIPS_PATH, 2, q)]), ['R2'])

    def test_r2b_anchors_are_the_data_files_stock_tables(self):
        tables = ns.load_data()['stockBindingTables']
        for name, digest in (('bindings_stock10015_body_Ih.tsv', '06c31b77'), ('bindings_stock10015_body_-a.tsv', 'aa06274c'),
                             ('bindings_stock10001_ch0001.tsv', '884045eb'), ('bindings_stock12035_body_UGp.tsv', 'a37da22a')):
            self.assertTrue(tables[name]['sha256'].startswith(digest), name)


def moved(hp=None, q=None):
    """(source tree with the travel on Hips_Position, the same clip after travel_on_move, source world root)."""
    if hp is None:
        hp, q = travel()
    source = clip([(ns.HP_PATH, 1, hp), (ns.HIPS_PATH, 2, q)], name='body')
    world = ns.world_root(source)
    tree = deepcopy(source)
    ns.travel_on_move(tree)
    return source, tree, world


def edit(tree, fn):
    """fn(samples) on the dense grid of a transformed clip (Move = columns 0..2, Hips_Position = 3..5)."""
    d = tree['m_MuscleClip']['m_Clip']['data']['m_DenseClip']
    s = dense(tree).copy()
    fn(s)
    d['m_SampleArray'] = s.ravel().tolist()
    tree['m_MuscleClip']['m_ValueArrayDelta'] = ns.endpoint_values(s)
    return tree


class RootMotionTest(unittest.TestCase):
    """R5a: the clip's world root must equal the undivided source, per frame, within 1e-6 m."""

    @classmethod
    def setUpClass(cls):
        cls.targets = ns.load_data_targets(None)
        cls.moves = cls.targets['moveValues']

    def check(self, tree, source, allow=None):
        return ns.root_motion_violations(tree, source, 't', self.moves, allow)

    def test_world_root_is_move_plus_hips_position(self):
        source, tree, world = moved()
        self.assertEqual(world.shape, (120, 3))
        self.assertTrue(np.array_equal(world, dense(source)[:, 0:3].astype(np.float64)))
        self.assertLess(float(np.abs(ns.world_root(tree) - world).max()), 1e-6)
        self.assertTrue(np.array_equal(ns.world_travel_xz(tree), ns.world_root(tree)[:, [0, 2]]))

    def test_world_root_reads_the_constant_section(self):
        hp, q = travel()
        move = np.stack([np.linspace(0, 1, 120), np.zeros(120), np.linspace(0, -2, 120)], axis=1).astype(np.float32)
        tree = clip([(ns.MOVE_PATH, 1, move), (ns.HIPS_PATH, 2, q)])
        packed = tree['m_MuscleClip']['m_Clip']['data']
        packed['m_ConstantClip']['data'] = [float(ns.REST_X), 0.9, float(ns.REST_Z)]
        tree['m_ClipBindingConstant']['genericBindings'].append(binding(ns.HP_PATH, 1))
        world = ns.world_root(tree)
        expected = move.astype(np.float64) + np.array([ns.REST_X, np.float32(0.9), ns.REST_Z])
        self.assertTrue(np.allclose(world, expected, atol=0, rtol=0))
        tree['m_ClipBindingConstant']['genericBindings'].insert(0, binding(ns.MOVE_PATH, 2))   # rotated Move
        self.assertIsNone(ns.world_root(tree))

    def test_world_root_includes_reference_and_model_root_position(self):
        source, tree, world = moved()
        shifted = clip([(ns.REFERENCE_PATH, 1, np.full((120, 3), 0.25)), (ns.HP_PATH, 1, travel()[0])])
        self.assertTrue(np.allclose(ns.world_root(shifted)[:, 0], world[:, 0] + 0.25))
        rooted = clip([('', 1, np.full((120, 3), -0.5)), (ns.HP_PATH, 1, travel()[0])])
        self.assertTrue(np.allclose(ns.world_root(rooted)[:, 2], world[:, 2] - 0.5))

    def test_undivided_transform_passes(self):
        _, tree, world = moved()
        found, entry = self.check(tree, world)
        self.assertEqual(found, [])
        self.assertTrue(entry['equal'])
        self.assertLess(entry['maxWorldDiffM'], 1e-6)
        found, _ = self.check(tree, world[:, [0, 2]])          # X/Z-only source samples
        self.assertEqual(found, [])

    def test_move_lane_division_fails_with_the_suit_value(self):
        """The refutation: the R17 division moved onto the Move lane (Hips_Position left at REST)."""
        for d in (0.963, 0.985, 1.015, 1.2):
            with self.subTest(d=d):
                _, tree, world = moved()
                edit(tree, lambda s: (s.__setitem__((slice(None), 0), s[:, 0] / np.float32(d)),
                                      s.__setitem__((slice(None), 2), s[:, 2] / np.float32(d))))
                found, entry = self.check(tree, world)
                self.assertEqual([v['check'] for v in found], ['R5a-ratio'], found)
                self.assertEqual(entry['division']['form'], 'travel relative to REST (X/Z)')
                self.assertAlmostEqual(entry['division']['factor'], d, delta=2e-6 * d)
                self.assertEqual(bool(entry['division']['suitMove']), d != 1.2)
                # the pre-fix R5a (absolute world ratio) does not see one constant ratio here
                self.assertGreater(entry['ratios']['absolute X/Z']['spreadP99'], ns.RATIO_SPREAD_MAX)
                # a division is never allowlistable
                found, _ = self.check(tree, world, allow={'body': 'test'})
                self.assertEqual([v['check'] for v in found], ['R5a-ratio'])

    def test_whole_pelvis_and_height_divisions_fail(self):
        _, tree, world = moved()
        edit(tree, lambda s: s.__setitem__((slice(None), [0, 2, 3, 5]), s[:, [0, 2, 3, 5]] / np.float32(0.963)))
        found, entry = self.check(tree, world)
        self.assertEqual([v['check'] for v in found], ['R5a-ratio'])
        self.assertEqual(entry['division']['form'], 'absolute X/Z')
        _, tree, world = moved()
        edit(tree, lambda s: s.__setitem__((slice(None), 4), s[:, 4] / np.float32(0.963)))
        found, entry = self.check(tree, world)
        self.assertEqual([v['check'] for v in found], ['R5a-ratio'])
        self.assertEqual(entry['division']['form'], 'absolute Y (pelvis height)')
        self.assertTrue(entry['division']['suitMove'])

    def test_any_difference_above_1e6_fails_unless_allowlisted(self):
        _, tree, world = moved()
        edit(tree, lambda s: s.__setitem__((60, 0), s[60, 0] + np.float32(2e-6)))
        found, entry = self.check(tree, world)
        self.assertEqual([v['check'] for v in found], ['R5a-diff'])
        self.assertEqual(entry['maxDiffFrame'], 60)
        self.assertEqual(entry['framesOverTolerance'], 1)
        found, entry = self.check(tree, world, allow={'body': 'source re-timed on purpose (test)'})
        self.assertEqual(found, [])
        self.assertIn('allowlisted', entry['result'])
        found, _ = self.check(tree, world, allow={'other clip': 'not this one'})
        self.assertEqual([v['check'] for v in found], ['R5a-diff'])
        found, _ = self.check(tree, world, allow={'body': {'reason': 'bounded', 'maxDiffM': 1e-6}})
        self.assertEqual([v['check'] for v in found], ['R5a-diff'])
        for bad in ({'body': ''}, {'body': {'maxDiffM': 1}}, {'': 'x'}, {'body': {'reason': 'x', 'maxDiffM': -1}}):
            with self.subTest(bad=bad), self.assertRaises(ns.Stop):
                self.check(tree, world, allow=bad)
        # a non-constant wobble (the hp_wobble shape, on the travel) and a constant offset fail too
        for fn in (lambda s: s.__setitem__((slice(None), 0), s[:, 0] + (0.001 * np.sin(np.arange(120) / 30)).astype(np.float32)),
                   lambda s: s.__setitem__((slice(None), 2), s[:, 2] + np.float32(0.01))):
            _, tree, world = moved()
            found, _ = self.check(edit(tree, fn), world)
            self.assertEqual([v['check'] for v in found], ['R5a-diff'])

    def test_difference_within_1e6_passes(self):
        _, tree, world = moved()
        edit(tree, lambda s: s.__setitem__((60, 0), s[60, 0] + np.float32(4e-7)))
        found, entry = self.check(tree, world)
        self.assertEqual(found, [])
        self.assertLess(entry['maxWorldDiffM'], 1e-6)

    def test_uncomparable_source_fails(self):
        _, tree, world = moved()
        for source in (world[:-1], world[:, :1], np.full_like(world, np.nan)):
            found, _ = self.check(tree, source)
            self.assertEqual([v['check'] for v in found], ['R5a-unproven'])
        found, _ = self.check(clip([(ns.HIPS_PATH, 2, travel()[1])]), world)     # no Hips_Position lane
        self.assertEqual([v['check'] for v in found], ['R5a-unproven'])

    def test_clip_violations_source_mode_and_require_proof(self):
        targets = ns.load_data_targets(None)
        _, tree, world = moved()
        self.assertEqual(ns.clip_violations(tree, 't', targets, source_travel=world), [])
        self.assertEqual([v['check'] for v in ns.clip_violations(tree, 't', targets, require_proof=True)],
                         ['R5a-unproven'])
        self.assertEqual(ns.clip_violations(tree, 't', targets), [])           # the pre-fix call is unchanged
        edit(tree, lambda s: s.__setitem__((slice(None), [0, 2]), s[:, [0, 2]] / np.float32(1.015)))
        self.assertEqual(ns.clip_violations(tree, 't', targets), [])           # a pack alone cannot see it ...
        found = ns.clip_violations(tree, 't', targets, source_travel=world)    # ... the converter's source can
        self.assertEqual([(v['rule'], v.get('check')) for v in found], [('R5', 'R5a-ratio')])
        # a non-body clip (camera) is not asked for proof
        camera = clip([('Camera', 1, np.zeros((120, 3)))])
        self.assertEqual(ns.clip_violations(camera, 't', targets, require_proof=True), [])


def empty_pack(path):
    """A .sifasmv zip with a manifest and no Unity payload (gate: nothing to check)."""
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('manifest.json', json.dumps({'targets': {}}))


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.delivery = self.root / 'SIFAC-test-R1.sifasmv'
        self.staged = ns.staging_path(self.delivery)
        empty_pack(self.staged)

    def tearDown(self):
        self.dir.cleanup()

    def test_staging_name_is_not_a_pack_name(self):
        self.assertEqual(self.staged.parent, self.delivery.parent)
        self.assertNotEqual(self.staged.suffix, '.sifasmv')
        self.assertEqual(list(self.root.glob('*.sifasmv')), [])

    def test_pass_renames_to_the_delivery_name(self):
        digest = sha256(self.staged.read_bytes()).hexdigest()
        violations, info = ns.publish(self.staged, self.delivery, json_out=self.root / 'gate.json')
        self.assertEqual(violations, [])
        self.assertTrue(self.delivery.is_file())
        self.assertFalse(self.staged.exists())
        self.assertEqual(sha256(self.delivery.read_bytes()).hexdigest(), digest)
        self.assertEqual(info['publish']['sha256'], digest)
        self.assertTrue(json.loads((self.root / 'gate.json').read_text())['pass'])

    def test_failure_never_writes_the_delivery_name(self):
        bad = [{'rule': 'R5', 'where': 'x', 'detail': 'test'}]
        with mock.patch.object(ns, 'gate', return_value=(bad, {'R5a': []})):
            violations, info = ns.publish(self.staged, self.delivery)
        self.assertEqual(violations, bad)
        self.assertFalse(self.delivery.exists())
        self.assertFalse(self.staged.exists())
        self.assertTrue(ns.failed_path(self.delivery).is_file())
        self.assertFalse(info['publish']['published'])

    def test_cli_exit_status(self):
        bad = [{'rule': 'R2', 'where': 'x', 'detail': 'test'}]
        with mock.patch.object(ns, 'gate', return_value=(bad, {'R5a': 'not evaluated'})), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(ns.main(['publish', str(self.staged), str(self.delivery)]), 1)
        self.assertFalse(self.delivery.exists())
        empty_pack(self.staged)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(ns.main(['publish', str(self.staged), str(self.delivery)]), 0)
        self.assertTrue(self.delivery.is_file())

    def test_refusals(self):
        empty_pack(self.delivery)
        with self.assertRaises(ns.Stop):
            ns.publish(self.delivery, self.delivery)                         # gated under the delivery name
        other = self.root / 'sub'
        other.mkdir()
        with self.assertRaises(ns.Stop):
            ns.publish(self.staged, other / self.delivery.name)              # not an atomic rename
        with self.assertRaises(ns.Stop):
            ns.publish(self.root / 'missing.ungated', self.delivery)

    def test_a_pack_changed_during_the_gate_is_not_published(self):
        def tamper(path, **_):
            Path(path).write_bytes(b'changed')
            return [], {'R5a': []}
        self.delivery.unlink(missing_ok=True)
        with mock.patch.object(ns, 'gate', side_effect=tamper), self.assertRaises(ns.Stop):
            ns.publish(self.staged, self.delivery)
        self.assertFalse(self.delivery.exists())

    def test_gate_stop_leaves_the_staging_name(self):
        with mock.patch.object(ns, 'gate', side_effect=ns.Stop('unreadable')), self.assertRaises(ns.Stop):
            ns.publish(self.staged, self.delivery)
        self.assertTrue(self.staged.exists())
        self.assertFalse(self.delivery.exists())

    def test_gate_options_on_an_empty_pack(self):
        source = self.root / 'source.json'
        source.write_text(json.dumps({'clips': {'body': [[0, 0.9, 0], [0.1, 0.9, 0.2]]}}))
        loaded = ns.load_source_travel(source)
        self.assertEqual(loaded['body'].shape, (2, 3))
        violations, info = ns.gate(self.staged, source_travel=loaded, allow={'body': 'x'}, require_proof=True)
        self.assertEqual(violations, [])
        self.assertEqual(info['sourceTravelUnused'], ['body'])
        self.assertEqual(info['allowlistUnused'], ['body'])
        for text in ('{}', '{"clips": {"a": [[1, 2]]}}', '{"clips": {"a": [[1], [2]]}}'):
            source.write_text(text)
            with self.subTest(text=text), self.assertRaises(ns.Stop):
                ns.load_source_travel(source)
        self.assertEqual(ns._allow_arguments(['a=b=c']), {'a': 'b=c'})
        with self.assertRaises(ns.Stop):
            ns._allow_arguments(['a='])


if __name__ == '__main__':
    unittest.main()
