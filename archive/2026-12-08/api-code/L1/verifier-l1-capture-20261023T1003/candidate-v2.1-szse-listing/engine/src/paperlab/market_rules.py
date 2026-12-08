"""Normal continuing A-share LIMIT orders only; not listing/status evidence.

SSE 2026 rules 3.3.17, 6.6-6.8 and SZSE 2026 rules 3.3.8-3.3.19
(effective 2026-07-06). Existing main-board and STAR rules are preserved.
"""
import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

RULE_POLICY = "NORMAL_MAIN_STAR_CHINEXT_LIMIT_V2_20261022"
TICK = Decimal(".01")


def rounded_boundary(value, benchmark, upper):
    value = value.quantize(TICK, rounding=ROUND_HALF_UP)
    if abs(value - benchmark) < TICK:
        value = benchmark + (TICK if upper else -TICK)
    return max(TICK, value)


@dataclass(frozen=True)
class NormalLimitRule:
    market: str
    minimum: int
    increment: int
    maximum: int
    daily_rate: Decimal
    wider_ten_ticks: bool

    def valid_quantity(self, side, quantity, holding=0):
        if type(quantity) is not int or not 0 < quantity <= self.maximum:
            return False
        if side == "SELL" and quantity == holding:
            return True  # The complete residual may be smaller than minimum.
        return quantity >= self.minimum and (quantity-self.minimum) % self.increment == 0

    def bands(self, pre_close):
        base = Decimal(str(pre_close))
        return tuple(float(rounded_boundary(base*(1+sign*self.daily_rate), base, sign>0))
                     for sign in (1, -1))

    def cage(self, benchmark, side):
        base = Decimal(str(benchmark))
        upper = side == "BUY"
        value = base * (Decimal("1.02") if upper else Decimal(".98"))
        if self.wider_ten_ticks:
            value = max(value, base+10*TICK) if upper else min(value, base-10*TICK)
        return rounded_boundary(value, base, upper)


def normal_limit_rule(symbol):
    if isinstance(symbol, str):
        if re.fullmatch(r"688\d{3}\.XSHG", symbol):
            return NormalLimitRule("STAR", 200, 1, 100_000, Decimal(".2"), False)
        if re.fullmatch(r"(?:300|301)\d{3}\.XSHE", symbol):
            return NormalLimitRule("CHINEXT", 100, 100, 300_000, Decimal(".2"), True)
        if re.fullmatch(r"(?:600|601|603|605)\d{3}\.XSHG", symbol):
            return NormalLimitRule("SH_MAIN", 100, 100, 1_000_000, Decimal(".1"), True)
        if re.fullmatch(r"(?:000|001|002|003)\d{3}\.XSHE", symbol):
            return NormalLimitRule("SZ_MAIN", 100, 100, 1_000_000, Decimal(".1"), True)
    raise ValueError("ONLY_NORMAL_SH_SZ_MAIN_STAR_OR_CHINEXT_SUPPORTED")
