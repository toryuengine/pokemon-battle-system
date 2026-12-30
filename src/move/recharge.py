from move.base_move import CATEGORY_STATUS, BaseMove


# 反動で動けないターンに、技の代わりに置く「行動しない」ことを表す技（move.jsonに存在しないため、自前で属性を設定する）
# 本編では反動のターンに技を選ぶ画面が出ず、必ず動けない（Battle.can_act）ので、実際に出ることは無い。
# 優先度は通常の技と同じ0で、行動順を決めるためだけに使う
class Recharge(BaseMove):
    def __init__(self):
        self.id = -2
        self.name = "反動"
        self.type = "ノーマル"
        self.category = CATEGORY_STATUS
        self.power = 0
        self.pp = 1
        self.hitrate = 0
        self._init_extra_defaults()
        self.effects = []
