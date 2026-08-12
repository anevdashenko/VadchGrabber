from __future__ import annotations

import unittest
from unittest.mock import patch

from app.delay import jittered_delay_ms


class DelayJitterTests(unittest.TestCase):
    def test_zero_base_stays_zero(self) -> None:
        self.assertEqual(jittered_delay_ms(0), 0)
        self.assertEqual(jittered_delay_ms(-10), 0)

    def test_jitter_stays_within_fraction(self) -> None:
        base = 1000
        with patch("app.delay.random.randint", return_value=250):
            self.assertEqual(jittered_delay_ms(base, fraction=0.25), 1250)
        with patch("app.delay.random.randint", return_value=-250):
            self.assertEqual(jittered_delay_ms(base, fraction=0.25), 750)

    def test_jitter_never_negative(self) -> None:
        with patch("app.delay.random.randint", return_value=-100):
            self.assertEqual(jittered_delay_ms(10, fraction=0.25), 0)


if __name__ == "__main__":
    unittest.main()
