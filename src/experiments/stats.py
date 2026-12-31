"""成績の誤差の計算（標準誤差・95%信頼区間）。差が偶然かどうかを判断するために使う。

どれも「1回ごとの結果は互いに独立」という前提の、標本が大きいときの近似。
"""
import math
from typing import Optional, Sequence, Tuple

# 正規分布で、両側95%になる値
Z_95 = 1.96


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


# 平均の標準誤差 = 標本標準偏差 ÷ √回数。1回だけなら、ばらつきが分からないのでNone
def standard_error(values: Sequence[float]) -> Optional[float]:
    if len(values) < 2:
        return None
    average = mean(values)
    total = 0.0
    for value in values:
        total += (value - average) ** 2
    return math.sqrt(total / (len(values) - 1) / len(values))


# 平均の95%信頼区間の、片側の幅（平均±この値）
def margin_95(values: Sequence[float]) -> Optional[float]:
    error = standard_error(values)
    return None if error is None else Z_95 * error


# 勝率の95%信頼区間（ウィルソンの方法）。0勝・全勝や、回数が少ないときでも、幅が0になったり0〜1をはみ出したりしない
#   中心 = (p + z²/2n) ÷ (1 + z²/n)、幅 = z√(p(1-p)/n + z²/4n²) ÷ (1 + z²/n)
def win_rate_interval(wins: int, battles: int) -> Tuple[float, float]:
    rate = wins / battles
    scale = 1 + Z_95 ** 2 / battles
    center = (rate + Z_95 ** 2 / (2 * battles)) / scale
    width = Z_95 * math.sqrt(rate * (1 - rate) / battles + Z_95 ** 2 / (4 * battles ** 2)) / scale
    return max(0.0, center - width), min(1.0, center + width)


# 同じ条件で走らせた2つの結果の差（valuesの平均 − baselineの平均）と、その95%信頼区間の片側の幅
# 1回ごとの差のばらつきから計算するので、同じ相手・同じ候補から始めたことで揃った分だけ、幅が狭くなる
def paired_difference(values: Sequence[float], baseline: Sequence[float]) -> Tuple[float, Optional[float]]:
    if len(values) != len(baseline):
        raise ValueError(f"lengths differ: {len(values)}, {len(baseline)}")
    differences = []
    for value, base in zip(values, baseline):
        differences.append(value - base)
    return mean(differences), margin_95(differences)
