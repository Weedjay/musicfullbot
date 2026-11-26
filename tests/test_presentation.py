import unittest

from musicfull.presentation import SessionTiming, format_duration


class Clock:
    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class SessionTimingTests(unittest.TestCase):
    def test_elapsed_freezes_when_session_stops(self):
        clock = Clock()
        timing = SessionTiming(clock)
        timing.start()
        clock.advance(12.5)
        self.assertEqual(timing.elapsed, 12.5)
        timing.stop()
        clock.advance(60)
        self.assertEqual(timing.elapsed, 12.5)
        self.assertEqual(timing.elapsed_text, '00:12')
        timing.stop()
        self.assertEqual(timing.elapsed, 12.5)

    def test_resume_baseline_excludes_restored_downloads_from_rate(self):
        clock = Clock()
        timing = SessionTiming(clock)
        timing.start()
        timing.observe(downloaded=72, target=100)
        clock.advance(30)
        timing.observe(downloaded=73, target=100)
        self.assertIsNone(timing.eta)
        clock.advance(30)
        timing.observe(downloaded=74, target=100)
        # Two new downloads in a minute, 26 remaining: thirteen minutes.
        self.assertEqual(timing.eta, 780)
        self.assertEqual(timing.eta_text, '13:00')

    def test_eta_requires_two_new_downloads_and_positive_elapsed(self):
        clock = Clock()
        timing = SessionTiming(clock)
        timing.start()
        self.assertIsNone(timing.eta)
        timing.observe(downloaded=0, target=10)
        timing.observe(downloaded=2, target=10)
        self.assertIsNone(timing.eta)
        clock.advance(10)
        self.assertEqual(timing.eta, 40)
        timing.stop()
        self.assertIsNone(timing.eta)
        self.assertEqual(timing.eta_text, '—')

    def test_completion_and_excess_never_produce_negative_eta(self):
        clock = Clock()
        timing = SessionTiming(clock)
        timing.start()
        timing.observe(downloaded=0, target=3)
        clock.advance(60)
        timing.observe(downloaded=2, target=3)
        self.assertEqual(timing.eta, 30)
        timing.observe(downloaded=3, target=3)
        self.assertEqual(timing.eta, 0)
        timing.observe(downloaded=4, target=3)
        self.assertEqual(timing.eta, 0)

    def test_start_and_reset_clear_timing_and_previous_baseline(self):
        clock = Clock()
        timing = SessionTiming(clock)
        timing.start()
        timing.observe(downloaded=70, target=100)
        clock.advance(10)
        timing.observe(downloaded=72, target=100)
        self.assertIsNotNone(timing.eta)
        timing.start()
        self.assertEqual(timing.elapsed, 0)
        self.assertIsNone(timing.eta)
        timing.observe(downloaded=0, target=3)
        clock.advance(10)
        timing.observe(downloaded=2, target=3)
        self.assertEqual(timing.eta, 5)
        timing.reset()
        clock.advance(10)
        self.assertFalse(timing.running)
        self.assertEqual(timing.elapsed, 0)
        self.assertEqual(timing.elapsed_text, '00:00')
        self.assertIsNone(timing.eta)

    def test_duration_format_covers_minutes_hours_and_unavailable_estimates(self):
        for seconds, expected in ((None, '—'), (0, '00:00'), (65.9, '01:05'),
                                  (3599, '59:59'), (3600, '01:00:00'),
                                  (3665, '01:01:05'), (86400, '24:00:00')):
            with self.subTest(seconds=seconds):
                self.assertEqual(format_duration(seconds), expected)


if __name__ == '__main__':
    unittest.main()
