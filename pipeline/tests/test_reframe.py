import unittest
from unittest.mock import Mock

import numpy as np

from clipforge.reframe import Face, Tracker, detect_scene_cuts, filter_static_avatars, measure_faces, plan_shots, winners


def face(x: float, mouth: float = 0) -> Face:
    return Face(x, .45, .12, .24, mouth)


class FramingTest(unittest.TestCase):
    def test_tracking_survives_reordering_and_brief_occlusion(self) -> None:
        tracker = Tracker()
        first = tracker.update(0, [face(.2), face(.8)])
        self.assertEqual(tracker.update(1, [face(.78), face(.22)]), {1: face(.22), 2: face(.78)})
        self.assertEqual(tracker.update(2, []), {})
        self.assertEqual(set(tracker.update(3, [face(.21), face(.79)])), set(first))
        self.assertNotIn(1, tracker.update(8, [face(.21)]))

    def test_mouth_motion_requires_speech_and_audio(self) -> None:
        frames = [{1: face(.2), 2: face(.8, .04 * (i % 2))} for i in range(20)]
        energy = np.ones(20)
        energy[5:7] = 0
        frames[9] = {}
        words = [{"start": .1, "end": 1}]
        votes = winners(frames, energy, words)
        self.assertEqual(votes[:10], [None, 2, 2, 2, 2, None, None, 2, 2, None])
        self.assertEqual(votes[10:], [None] * 10)
        for frame in frames:
            if frame:
                frame[1] = frame[2]
        self.assertEqual(winners(frames, energy, words), [None] * 20)

    def test_switch_needs_seven_samples_and_uncertainty_holds_speaker(self) -> None:
        faces = {1: face(.2), 2: face(.8)}
        votes = [1] * 8 + [2] * 6 + [None] + [2] * 7
        frames = [faces] * len(votes)
        shots, speakers = plan_shots(frames, votes, np.ones(len(votes)), [])
        self.assertEqual(speakers, [1] * 8 + [None] * 7 + [2] * 7)
        self.assertEqual(shots, [(1,)] * 15 + [(2,)] * 7)

    def test_visible_fallback_and_one_second_without_faces(self) -> None:
        center = {1: face(.2), 2: face(.5)}
        frames = [{}] + [{1: face(.2)}] * 3 + [center, {2: face(.5)}] + [{}] * 11
        frames.append({3: face(.2), 4: face(.5)})
        votes = [None, 1, 1, 1] + [None] * (len(frames) - 4)
        shots, _ = plan_shots(frames, votes, np.zeros(len(frames)), [])
        self.assertEqual(shots, [(None,)] + [(1,)] * 4 + [(2,)] * 11 + [(), (4,)])

    def test_mouth_patch_motion_when_landmarks_fail(self) -> None:
        detector, landmarker = Mock(), Mock()
        detector.detect.return_value = (None, [[40, 40, 40, 40, 0, 0, 0, 0, 0, 0, 52, 70, 68, 70, .9]])
        landmarker.detect.return_value.face_landmarks = []
        frame = np.zeros((60, 80, 3), dtype=np.uint8)
        tracker, previous = Tracker(), {}
        frames = []
        for tick in range(5):
            frame[32:38, 26:34] = 255 * (tick % 2)
            frames.append(measure_faces(frame, detector, landmarker, tracker, tick, previous))
        detector.setInputSize.assert_called_with((160, 120))
        image = landmarker.detect.call_args.args[0]
        self.assertEqual((image.width, image.height), (256, 256))
        self.assertIsNone(frames[1][1].mouth)
        self.assertGreater(frames[1][1].motion, .1)
        self.assertEqual(winners(frames, np.ones(5), [{"start": 0, "end": .5}]), [1] * 5)

    def test_split_only_with_both_faces_visible(self) -> None:
        votes = [1] * 9 + [2] * 8 + [1] * 12
        frames = [{1: face(.2), 2: face(.8)} for _ in votes]
        del frames[4][2]
        shots, _ = plan_shots(frames, votes, np.ones(len(votes)), [])
        self.assertEqual(shots[4], (1,))
        self.assertEqual(shots[9:24], [(1, 2)] * 15)
        self.assertEqual(shots[-1], (1,))

    def test_reaction_needs_mark_spike_and_visible_listener(self) -> None:
        frames = [{1: face(.2), 2: face(.8)} for _ in range(30)]
        votes = [1] * len(frames)
        energy = np.full(30, .1)
        def shots(marks: list[float]) -> list[tuple[int, ...]]:
            return plan_shots(frames, votes, energy, marks)[0]
        self.assertEqual(shots([1.1]), [(1,)] * 30)
        energy[10] = .6
        self.assertEqual(shots([]), [(1,)] * 30)
        self.assertEqual(shots([1.1])[10:20], [(2,)] * 9 + [(1,)])
        del frames[15][2]
        self.assertEqual(shots([1.1]), [(1,)] * 30)

    def test_static_sidebar_avatar_filtered(self) -> None:
        sidebar_icon = Face(0.05, 0.35, 0.04, 0.08, None, motion=0.0, has_landmarks=False)
        real_speaker = Face(0.55, 0.40, 0.14, 0.25, 0.03, motion=0.04, has_landmarks=True)
        frames = [{1: sidebar_icon, 2: real_speaker} for _ in range(10)]
        cleaned = filter_static_avatars(frames)
        self.assertTrue(all(1 not in f and 2 in f for f in cleaned))

    def test_multi_speaker_reaction_picks_expressive_panelist(self) -> None:
        frames = [{
            1: Face(0.2, 0.45, 0.12, 0.24, 0.04 * (i % 2), expression=0.1),
            2: Face(0.5, 0.45, 0.12, 0.24, 0.0, expression=0.05),
            3: Face(0.8, 0.45, 0.12, 0.24, 0.0, expression=0.85 if i >= 9 else 0.05),
        } for i in range(30)]
        votes = [1] * len(frames)
        energy = np.full(30, 0.1)
        energy[10] = 0.65
        shots, _ = plan_shots(frames, votes, energy, [1.0])
        self.assertEqual(shots[10:20], [(3,)] * 9 + [(1,)])

    def test_scene_cut_detection(self) -> None:
        a = np.zeros((16, 16), dtype=np.float32)
        a[2, 2] = 1.0
        b = np.zeros((16, 16), dtype=np.float32)
        b[12, 12] = 1.0
        self.assertEqual(detect_scene_cuts([a, a, b, b]), {2})

    def test_measure_faces_downscales_high_res_yunet_input(self) -> None:
        detector, landmarker = Mock(), Mock()
        # 1920x1080 downscales to 960x540 (2x scale factor); box at (400, 150, 120, 140) -> center (0.479, 0.407)
        detector.detect.return_value = (None, [[400, 150, 120, 140, 0, 0, 0, 0, 0, 0, 440, 240, 480, 240, .95]])
        landmarker.detect.return_value.face_landmarks = []
        landmarker.detect.return_value.face_blendshapes = []
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        tracked = measure_faces(frame, detector, landmarker, Tracker(), 0, {})
        detector.setInputSize.assert_called_with((960, 540))
        self.assertAlmostEqual(tracked[1].x, (400 + 60) / 960, places=3)
        self.assertAlmostEqual(tracked[1].y, (150 + 70) / 540, places=3)
        self.assertAlmostEqual(tracked[1].width, 120 / 960, places=3)
        self.assertAlmostEqual(tracked[1].height, 140 / 540, places=3)
