import unittest
from unittest.mock import Mock

import numpy as np

from clipforge.reframe import Face, Tracker, measure_faces, plan_shots, winners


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
