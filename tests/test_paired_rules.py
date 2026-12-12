"""Synthetic mechanism checks independent of the paired evaluation fixtures."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from dgsi.paired_rules import decide
from dgsi.skill_delivery import DeliveryError


BASE = {
    'heater': dict(elapsed_s=31, delay_s=30, temp_rise_c=4, off_limit_w=1,
                   power_w=9, dedicated_channel=True),
    'solar': dict(sunlit=True, comparable=True, lower_bound_w=80, power_w=79),
    'downlink': dict(in_area=True, permitted=True, plan_mbps=100, request_mbps=80,
                     actual_mbps=70, tolerance_mbps=2),
}


class PairedRulesTests(unittest.TestCase):
    def check(self, mechanism, status, **changes):
        obs = {**BASE[mechanism], **changes}
        result = decide(mechanism, obs.copy())
        self.assertIsInstance(result, dict)
        self.assertEqual(result['status'], status, obs)
        self.assertRegex(result['explanation'], r'[\u3400-\u9fff]')
        return result

    def test_heater_temperature_rise_alone_is_inconclusive(self):
        for power, expected in [(9, 'SUPPORTED'), (1, 'NOT_SUPPORTED'),
                                (0, 'NOT_SUPPORTED'), (None, 'UNRESOLVED')]:
            with self.subTest(power_w=power):
                self.check('heater', expected, power_w=power)
        self.check('heater', 'SUPPORTED', temp_rise_c=0, power_w=1.01)
        self.check('heater', 'NOT_SUPPORTED', off_limit_w=0, power_w=0)
        for elapsed in (29, 30):
            self.check('heater', 'UNRESOLVED', elapsed_s=elapsed)
        for dedicated in (False, None):
            self.check('heater', 'UNRESOLVED', dedicated_channel=dedicated)

    def test_solar_zero_output_requires_sunlight_and_comparable_reference(self):
        for power, expected in [(0, 'SUPPORTED'), (79.99, 'SUPPORTED'),
                                (80, 'NOT_SUPPORTED'), (81, 'NOT_SUPPORTED'),
                                (None, 'UNRESOLVED')]:
            with self.subTest(power_w=power):
                self.check('solar', expected, power_w=power)
        for key in ('sunlit', 'comparable'):
            for value in (False, None):
                self.check('solar', 'UNRESOLVED', power_w=0, **{key: value})
        self.check('solar', 'UNRESOLVED', power_w=0, lower_bound_w=None)

    def test_downlink_separates_plan_and_request_and_uses_strict_tolerance(self):
        # A plan shortfall alone does not imply an unmet request, or vice versa.
        for changes, status, plan_gap, request_gap in [
            (dict(actual_mbps=80), 'NOT_SUPPORTED', 20, 0),
            (dict(actual_mbps=78), 'NOT_SUPPORTED', 22, 2),
            (dict(actual_mbps=77.5), 'SUPPORTED', 22.5, 2.5),
            (dict(plan_mbps=70), 'SUPPORTED', 0, 10),
            (dict(actual_mbps=105), 'NOT_SUPPORTED', -5, -25),
            (dict(plan_mbps=None), 'SUPPORTED', None, 10),
            (dict(actual_mbps=0, tolerance_mbps=0), 'SUPPORTED', 100, 80),
            (dict(actual_mbps=80, tolerance_mbps=0), 'NOT_SUPPORTED', 20, 0),
            (dict(actual_mbps=None), 'UNRESOLVED', None, None),
            (dict(request_mbps=None), 'UNRESOLVED', 30, None),
            (dict(request_mbps=0, actual_mbps=0), 'UNRESOLVED', 100, None),
        ]:
            with self.subTest(**changes):
                result = self.check('downlink', status, **changes)
                for key, expected in [('plan_gap_mbps', plan_gap), ('request_gap_mbps', request_gap)]:
                    self.assertNotIsInstance(result[key], bool)
                    self.assertEqual(result[key], expected)

    def test_downlink_requires_opportunity_even_at_zero_throughput(self):
        for key in ('in_area', 'permitted'):
            for value in (False, None):
                with self.subTest(key=key, value=value):
                    result = self.check('downlink', 'UNRESOLVED', actual_mbps=0, **{key: value})
                    self.assertEqual(result['plan_gap_mbps'], 100)
                    self.assertIsNone(result['request_gap_mbps'])

    def test_observations_require_exact_keys_even_for_nullable_fields(self):
        for mechanism, obs in BASE.items():
            for invalid in (None, []):
                with self.subTest(mechanism=mechanism, obs=invalid), self.assertRaises(DeliveryError):
                    decide(mechanism, invalid)
            for key in obs:
                with self.subTest(mechanism=mechanism, missing=key), self.assertRaises(DeliveryError):
                    decide(mechanism, {k: v for k, v in obs.items() if k != key})
            with self.subTest(mechanism=mechanism, extra=True), self.assertRaises(DeliveryError):
                decide(mechanism, dict(obs, status='SUPPORTED'))

    def test_observations_reject_invalid_numbers_flags_and_nulls(self):
        nonnullable = {'elapsed_s', 'delay_s', 'temp_rise_c', 'off_limit_w', 'tolerance_mbps'}
        for mechanism, obs in BASE.items():
            for key, value in obs.items():
                invalid = ([0, 1, 'true'] if isinstance(value, bool) else
                           [-1, True, False, '1', float('nan'), float('inf'), -float('inf')])
                if key in nonnullable:
                    invalid.append(None)
                if key == 'lower_bound_w':
                    invalid.append(0)
                for bad in invalid:
                    with self.subTest(mechanism=mechanism, key=key, bad=bad), self.assertRaises(DeliveryError):
                        decide(mechanism, {**obs, key: bad})


if __name__ == '__main__':
    unittest.main()
