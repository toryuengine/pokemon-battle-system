from ability.shared import TypeAbsorbAbility

FLASH_FIRE_MULTIPLIER = 1.5


# もらいび: ほのお技を受けない。受けると、場にいる間自分のほのお技の威力が1.5倍
# 第4世代仕様で、自分がこおり状態のときは発動しない（ほのお技を受けて、こおりが解ける）
class FlashFire(TypeAbsorbAbility):
    absorbed_type = "ほのお"

    def __init__(self):
        super().__init__(id=60)
        self.is_active = False

    def on_switch_in(self, battle, pokemon):
        self.is_active = False

    def on_try_hit(self, battle, attacker, defender, move) -> bool:
        if defender.current_status.status_condition == "freeze":
            return False
        return super().on_try_hit(battle, attacker, defender, move)

    def on_absorb(self, battle, pokemon):
        self.is_active = True

    # 第4世代のもらいびは実数値ではなく、ダメージ式の途中（やけど・壁・天候と同じMod1）に掛かる
    def get_mod1_multiplier(self, attacker, move) -> float:
        if self.is_active and not move.is_typeless and move.type == "ほのお":
            return FLASH_FIRE_MULTIPLIER
        return 1.0
