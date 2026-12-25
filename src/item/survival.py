from item.base_item import BaseItem

FOCUS_BAND_CHANCE = 0.1


# きあいのタスキ: HP満タンで受けた技で瀕死になるところを、HP1で耐える（1回で消費）
# 第4世代仕様で、満タンで受けた複数回攻撃は最後まで耐え、その技が終わってから消費する
class FocusSash(BaseItem):
    consumed_after_enduring = True

    def try_endure_fatal_hit(self, battle, defender, had_full_hp: bool) -> bool:
        return had_full_hp


# きあいのハチマキ: 10%の確率で瀕死になる攻撃をHP1で耐える（消費しない）
class FocusBand(BaseItem):
    def try_endure_fatal_hit(self, battle, defender, had_full_hp: bool) -> bool:
        if battle.rng.random() >= FOCUS_BAND_CHANCE:
            return False
        battle.reveal_item(defender)
        return True
