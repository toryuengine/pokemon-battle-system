from move.base_move import BaseMove


# しっぺがえし: 相手がこのターン既に行動していれば（自分が後から行動すれば）威力が2倍になる
# 第4世代仕様で、このターンに交代してきた相手（もう行動しない）にも2倍になる
class Payback(BaseMove):
    def __init__(self):
        super().__init__(id=109)
        self.makes_contact = True
        self.effects = []

    def get_power(self, battle, attacker, defender) -> int:
        if battle is not None and not battle.will_still_act(defender):
            return self.power * 2
        return self.power
