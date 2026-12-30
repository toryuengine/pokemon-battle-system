from move.base_move import BaseMove


# ほえる: 相手を手持ちの他のポケモンに強制的に交代させる。みがわりは無視するが、まもる・みきりで防がれる
class Roar(BaseMove):
    def __init__(self):
        super().__init__(id=140)
        self.effects = [("force_switch",)]
        self.priority = -6
