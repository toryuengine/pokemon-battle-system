from move.base_move import BaseMove


# まねっこ: 場で最後に使われた技（自分が使った技も含む）を、その場で出す（Battle.perform_copycat）
class Copycat(BaseMove):
    def __init__(self):
        super().__init__(id=116)
        self.effects = []
        self.copies_last_used_move = True
        self.cannot_be_called_by_sleep_talk = True
