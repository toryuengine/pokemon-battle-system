from item.base_item import BaseItem

WIDE_LENS_MULTIPLIER = 1.1
ZOOM_LENS_MULTIPLIER = 1.2
EVASION_ITEM_MULTIPLIER = 0.9


# こうかくレンズ: 命中率1.1倍
class WideLens(BaseItem):
    def get_accuracy_multiplier(self, battle, attacker, defender) -> float:
        return WIDE_LENS_MULTIPLIER


# フォーカスレンズ: 相手がこのターン既に行動していれば命中率1.2倍（このターンに交代してきた相手も、もう行動しないので1.2倍）
class ZoomLens(BaseItem):
    def get_accuracy_multiplier(self, battle, attacker, defender) -> float:
        return 1.0 if battle.will_still_act(defender) else ZOOM_LENS_MULTIPLIER


# ひかりのこな・のんきのおこう: 持ち主に向けられた技の命中率0.9倍
class EvasionItem(BaseItem):
    def get_received_accuracy_multiplier(self) -> float:
        return EVASION_ITEM_MULTIPLIER
