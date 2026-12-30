from move.base_move import BaseMove


# ものまね: 相手が直前に使った技を写し、交代するまでPP5で使えるようにする
class Mimic(BaseMove):
    def __init__(self):
        super().__init__(id=117)
        self.effects = [("mimic",)]
