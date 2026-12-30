from move.base_move import CATEGORY_STATUS, BaseMove


# ふいうち: 優先度+1。相手がこのターン攻撃技を選んでいない（変化技・交代）、相手が既に行動した、
# または相手が反動（はかいこうせん等）で動けないターンなら失敗する
class SuckerPunch(BaseMove):
    def __init__(self):
        super().__init__(id=144)
        self.makes_contact = True
        self.effects = []
        self.priority = 1

    def try_execute(self, battle, attacker, defender) -> bool:
        selected_move = defender.current_status.selected_move_this_turn
        if defender.current_status.has_moved_this_turn or selected_move is None:
            return False
        # 反動で動けない相手も内部では技を選んでいるが、その技は出ないので、攻撃しようとしている扱いにしない
        if defender.current_status.must_recharge:
            return False
        return selected_move.category != CATEGORY_STATUS
