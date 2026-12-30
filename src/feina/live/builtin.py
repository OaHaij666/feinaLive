from .bilibili import bilibili
from .platforms import Platform


def named_room(value):
    if not value.strip():
        raise ValueError("请输入房间名称或编号")


def numeric_room(value):
    if not value.isascii() or not value.isdecimal() or int(value) <= 0:
        raise ValueError("请输入数字房间号")


SIMULATED = Platform("simulated", "模拟房间", "local", named_room, default_room="排练室 01")
BILIBILI = Platform("bilibili", "哔哩哔哩", "direct", numeric_room, bilibili, idle="连接中")
DOUYIN = Platform("douyin", "抖音中继", "relay", named_room, idle="等待授权中继")
