import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bind import compute_bind_nonce
from bot import MAX_GROSS_FRAC, MAX_SYMBOL_FRAC, cap_gross, ema, target_weight


class Signals(unittest.TestCase):
    def test_uptrend_gets_weight(self):
        closes = [100 * (1.0015 ** i) for i in range(200)]
        w = target_weight(closes)
        self.assertGreater(w, 0)
        self.assertLessEqual(w, MAX_SYMBOL_FRAC)

    def test_downtrend_flat(self):
        closes = [100 * (0.9985 ** i) for i in range(200)]
        self.assertEqual(target_weight(closes), 0.0)

    def test_flat_market_no_weight(self):
        self.assertEqual(target_weight([100.0] * 200), 0.0)

    def test_short_history_flat(self):
        self.assertEqual(target_weight([100.0, 101.0]), 0.0)

    def test_gross_cap(self):
        capped = cap_gross({"SPY": 0.12, "QQQ": 0.12, "AAPL": 0.12, "NVDA": 0.12})
        self.assertAlmostEqual(sum(capped.values()), MAX_GROSS_FRAC)

    def test_ema_tracks(self):
        self.assertAlmostEqual(ema([5.0] * 50, 12), 5.0)

    def test_bind_nonce_format(self):
        nonce = compute_bind_nonce("predicted-stocks-week-01", "acct", "agt_x")
        self.assertRegex(nonce, r"^mf1:[a-z2-7]{40}$")
        self.assertEqual(len(nonce), 44)

    def test_dip_in_uptrend_not_less_than_spike(self):
        base = [100 * (1.0015 ** i) for i in range(199)]
        dip = target_weight(base + [base[-1] * 0.97])
        spike = target_weight(base + [base[-1] * 1.03])
        self.assertGreaterEqual(dip, spike)


if __name__ == "__main__":
    unittest.main()
