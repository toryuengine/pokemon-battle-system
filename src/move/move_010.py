from move.base_move import BaseMove


# のろい: ゴーストタイプが使うと、まもる・みきりを無視して相手をのろい状態にする（みがわりには防がれる）
class Curse(BaseMove):
    def __init__(self):
        super().__init__(id=10)
        self.effects = [('curse',)]
        self.bypasses_protect = True
