import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sbench.sources import fx

RSS = """<?xml version="1.0"?><rates><generator>x</generator>
<item><fullname>ДОЛЛАР США</fullname><title>USD</title><description>480,55</description><quant>1</quant></item>
<item><fullname>ЕВРО</fullname><title>EUR</title><description>560.1</description><quant>1</quant></item>
<item><fullname>РУБЛЬ</fullname><title>RUB</title><description>60</description><quant>10</quant></item>
<item><fullname>ИЕНА</fullname><title>JPY</title><description>330</description><quant>100</quant></item></rates>"""


class FxTests(unittest.TestCase):
    def test_parse_rates_normalises_quantity_and_comma(self):
        r = fx.parse_rates(RSS)
        self.assertEqual((r["USD"], r["EUR"], r["RUB"], r["RUR"]), (480.55, 560.1, 6.0, 6.0))
        self.assertNotIn("JPY", r)

    def test_absurd_value_is_dropped(self):
        self.assertNotIn("USD", fx.parse_rates(RSS, {"USD": 50}))

    def test_dtd_rejected(self):
        with self.assertRaises(ValueError):
            fx.parse_rates('<!DOCTYPE x [<!ENTITY a "b">]><rates/>')


if __name__ == "__main__":
    unittest.main()
