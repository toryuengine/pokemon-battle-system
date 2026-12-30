from move.base_move import BaseMove


# ゆめくい: ねむっている相手にしか効かない。与えたダメージの半分を回復する
# (相手がヘドロえきでも回復する。みがわりがいる相手には失敗する。第4世代仕様)
class DreamEater(BaseMove):
    def __init__(self):
        super().__init__(id=112)
        self.effects = [('drain', 0.5)]

    def try_execute(self, battle, attacker, defender) -> bool:
        return defender.current_status.status_condition == "sleep"
