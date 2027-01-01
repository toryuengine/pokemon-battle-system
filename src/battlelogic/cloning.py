"""対戦の状態の複製（Battle.clone の中身）。

copy.deepcopy と同じ考え方だが、対戦で使う型だけを扱って速くしたもの。属性の名前を書き並べないので、
Pokemon 等に新しい状態を足しても、複製し忘れることがない。
"""

# 書き換わらないので、そのまま共有してよい型
_SHARED_TYPES = frozenset((int, float, str, bool, type(None)))


# valueを、中から参照しているものごと複製する
# memoは「元のid → 複製」の表。同じものへの参照（例：場の個体と、それを締め付けている相手）が、複製の中でも同じものを指すようにする
def clone_object(value, memo: dict):
    value_type = type(value)
    if value_type in _SHARED_TYPES:
        return value
    key = id(value)
    if key in memo:
        return memo[key]
    if value_type is list:
        result = memo[key] = []
        for item in value:
            result.append(clone_object(item, memo))
        return result
    if value_type is dict:
        result = memo[key] = {}
        for name, item in value.items():
            result[name] = clone_object(item, memo)
        return result
    if value_type is tuple:
        items = []
        for item in value:
            items.append(clone_object(item, memo))
        result = memo[key] = tuple(items)
        return result
    # 中身は技のID等の、書き換わらない値だけ
    if value_type is set:
        result = memo[key] = set(value)
        return result
    # 関数・モジュール等が紛れ込んだら、黙って共有せずに気付けるようにする
    if not hasattr(value, "__dict__") or callable(value) or value_type.__module__ == "builtins":
        raise TypeError(f"cannot clone {value!r}")
    result = memo[key] = value_type.__new__(value_type)
    attributes = result.__dict__
    for name, item in value.__dict__.items():
        attributes[name] = item if type(item) in _SHARED_TYPES else clone_object(item, memo)
    return result
