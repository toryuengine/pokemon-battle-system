"""場に出ている個体の、プレイヤーに見える一時的な状態（場を退くと無くなるもの）の一覧。

どれも、かかったときに本編の画面でメッセージが出る。残りターン数は見えないので持たない。
対戦の経過（"volatile"イベント）と、Agentに渡す観測の両方で使う。
"""

# (状態の名前, その状態を持つCurrentStatusの属性)。属性が0・None・Falseでなければその状態になっている
# (行動のたびに両方の個体について調べるので、関数を呼ばずに属性を見るだけにしている)
VOLATILE_FLAGS = (
    ("confused", "confusion_turns_remaining"),
    ("substitute", "substitute_hp"),
    ("seeded", "is_seeded"),
    ("cursed", "is_cursed"),
    ("ingrained", "is_ingrained"),
    ("aqua_ring", "has_aqua_ring"),
    ("taunted", "taunt_turns_remaining"),
    ("encored", "encore_move"),
    ("disabled", "disabled_move"),
    ("tormented", "is_tormented"),
    ("perish_song", "perish_turns_remaining"),
    ("drowsy", "yawn_turns_remaining"),
    ("infatuated", "infatuated_by"),
    ("trapped", "trapped_by"),
    ("bound", "bound_turns_remaining"),
    ("charging", "charging_move"),
    ("recharging", "must_recharge"),
    ("identified", "is_identified"),
    ("magnet_rise", "magnet_rise_turns_remaining"),
    ("nightmare", "has_nightmare"),
    ("charged", "charge_turns_remaining"),
    ("stockpiled", "stockpile_count"),
    ("ability_suppressed", "is_ability_suppressed"),
    ("power_trick", "is_power_trick_active"),
    ("destiny_bond", "is_destiny_bond_active"),
    ("grudge", "is_grudge_active"),
)


# statusが今どの状態かを、上の順番の名前のタプルで返す
def get_volatile_names(status) -> tuple:
    values = vars(status)
    return tuple([name for name, attribute in VOLATILE_FLAGS if values[attribute]])
