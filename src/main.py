"""バトルファクトリーを遊ぶ入口。

    cd src
    python main.py                    人間が遊ぶ（python main.py play と同じ）
    python main.py watch --seed 3     AIの挑戦を見る等、interface/cli.py と同じ引数も使える
"""
import sys

from interface.cli import main

if __name__ == "__main__":
    # 何も指定しなければ遊ぶ
    main(sys.argv[1:] or ["play"])
