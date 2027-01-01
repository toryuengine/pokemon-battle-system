from readpokemondata import load_type_chart_data, load_type_data

# みやぶるでゴースト無効化を無視する対象タイプ（ノーマル/かくとう技がゴーストタイプに無効化される仕様の解除用）
TYPE_ID_NORMAL = 0
TYPE_ID_FIRE = 1
TYPE_ID_ICE = 5
TYPE_ID_FIGHTING = 6
TYPE_ID_GHOST = 13
TYPE_ID_GROUND = 8
TYPE_ID_FLYING = 9

_name_to_id = None


def _get_name_to_id():
    global _name_to_id
    if _name_to_id is None:
        name_to_id = {}
        for type_id, name in load_type_data().items():
            name_to_id[name] = int(type_id)
        _name_to_id = name_to_id
    return _name_to_id


def resolve_type_id(type_name_or_id):
    if isinstance(type_name_or_id, int):
        return type_name_or_id
    return _get_name_to_id()[type_name_or_id]


def get_multiplier(attack_type, defend_type) -> float:
    attack_id = resolve_type_id(attack_type)
    defend_id = resolve_type_id(defend_type)

    row = load_type_chart_data().get(str(attack_id))
    if row is None:
        return 1.0

    multiplier = row.get(str(defend_id))
    if multiplier is None:
        return 1.0
    return multiplier


def get_effectiveness(attack_type, defend_type1, defend_type2=None) -> float:
    multiplier = get_multiplier(attack_type, defend_type1)
    if defend_type2 is not None:
        multiplier *= get_multiplier(attack_type, defend_type2)
    return multiplier


# 守る側のタイプ（Noneを除き、重なりを除く）を、原作の相性表を調べる順に並べる
# 倍率は1つ掛けるたびに切り捨てるので、順番で結果が1変わる（奇数のダメージは 2倍→半減 なら元のまま、半減→2倍 なら1減る）
# 表はタイプの番号順だが、こおり→ほのお と ゴースト・ノーマル・かくとう→ゴースト だけ、その攻撃タイプの最後にある
# （プラチナの sTypeMatchupMultipliers）
def sort_by_chart_order(attack_id: int, defend_types) -> list:
    last_type_id = None
    if attack_id == TYPE_ID_ICE:
        last_type_id = TYPE_ID_FIRE
    elif attack_id in (TYPE_ID_NORMAL, TYPE_ID_FIGHTING, TYPE_ID_GHOST):
        last_type_id = TYPE_ID_GHOST
    unique_types = {type_id for type_id in defend_types if type_id is not None}
    return sorted(unique_types, key=lambda type_id: (type_id == last_type_id, type_id))


# moveがis_typeless(わるあがき等)なら常に等倍。そうでなければ通常通りタイプ相性を計算する
# ignore_ghost_immunity=True（みやぶる済みの相手）かつノーマル/かくとう技の場合は、
# 相手のゴーストタイプを無いものとして相性を計算する（ゴースト無効化の解除）
# 相手がくろいてっきゅうを持っている、またはねをはるで根を張っている場合、じめん技は相手のひこうタイプを無いものとして相性を計算する
def get_move_effectiveness(move, defender, ignore_ghost_immunity=False) -> float:
    multiplier = 1.0
    for factor in get_move_effectiveness_factors(move, defender, ignore_ghost_immunity):
        multiplier *= factor
    return multiplier


# get_move_effectivenessの倍率を、相手のタイプ1つずつに分けたリストで返す（原作の相性表の順）
# 第4世代のダメージ計算は、倍率を1つずつ掛けてそのたびに切り捨てるため、分けて使う
def get_move_effectiveness_factors(move, defender, ignore_ghost_immunity=False) -> list:
    if move.is_typeless:
        return []

    attack_id = resolve_type_id(move.type)

    ignored_type_ids = set()
    if ignore_ghost_immunity and attack_id in (TYPE_ID_NORMAL, TYPE_ID_FIGHTING):
        ignored_type_ids.add(TYPE_ID_GHOST)
    if attack_id == TYPE_ID_GROUND and defender.is_forced_grounded:
        ignored_type_ids.add(TYPE_ID_FLYING)

    defend_types = [t for t in (defender.type1, defender.type2) if t not in ignored_type_ids]
    defend_types = sort_by_chart_order(attack_id, defend_types)
    return [get_multiplier(attack_id, defend_type) for defend_type in defend_types]


def describe_effectiveness(multiplier: float) -> str:
    if multiplier == 0:
        return "こうかがない"
    if multiplier < 1:
        return "いまひとつ"
    if multiplier > 1:
        return "こうかはばつぐん"
    return "普通"
