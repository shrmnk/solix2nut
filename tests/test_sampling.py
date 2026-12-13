import unittest

from solix2nut.sampling import ChangeSampler


class SamplingTest(unittest.TestCase):
    def test_first_reading_emits(self):
        sampler = ChangeSampler(60, 900)
        self.assertEqual(sampler.offer({"soc_percent": 50}, 1000),
                         {"soc_percent": 50})

    def test_unchanged_within_interval_emits_nothing(self):
        sampler = ChangeSampler(60, 900)
        sampler.offer({"soc_percent": 50}, 1000)
        self.assertIsNone(sampler.offer({"soc_percent": 50}, 1030))

    def test_change_inside_interval_coalesces_then_emits(self):
        sampler = ChangeSampler(60, 900)
        sampler.offer({"soc_percent": 50}, 1000)
        self.assertIsNone(sampler.offer({"soc_percent": 51}, 1010))
        self.assertIsNone(sampler.offer({"soc_percent": 52}, 1020))
        # At the interval boundary the latest coalesced value emits.
        self.assertEqual(sampler.offer({"soc_percent": 52}, 1060),
                         {"soc_percent": 52})

    def test_change_after_interval_emits_immediately(self):
        sampler = ChangeSampler(60, 900)
        sampler.offer({"soc_percent": 50}, 1000)
        self.assertEqual(sampler.offer({"soc_percent": 49}, 1061),
                         {"soc_percent": 49})

    def test_heartbeat_emits_unchanged(self):
        sampler = ChangeSampler(60, 300)
        sampler.offer({"soc_percent": 50}, 1000)
        self.assertIsNone(sampler.offer({"soc_percent": 50}, 1200))
        self.assertEqual(sampler.offer({"soc_percent": 50}, 1300),
                         {"soc_percent": 50})

    def test_empty_reading_never_emits(self):
        sampler = ChangeSampler(60, 900)
        self.assertIsNone(sampler.offer({}, 1000))


if __name__ == "__main__":
    unittest.main()
