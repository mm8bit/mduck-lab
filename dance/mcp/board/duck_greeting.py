"""XGO Duck 原地打招呼。python3 duck_greeting.py 预览，加 --board 鸭子的IP 执行。"""

import argparse
import json
import secrets
import sys
import time
from ipaddress import IPv4Address
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


# 每一行依次为官方驾驶舱动作名、动作发出后的停留秒数、显示名称。
SEQUENCE = [
    ("head_left",   0.70, "向左看"),
    ("mouth_open",  0.35, "张嘴"),
    ("mouth_close", 0.40, "合嘴"),
    ("head_right",  0.85, "向右看"),
    ("mouth_open",  0.35, "张嘴"),
    ("mouth_close", 0.40, "合嘴"),
    ("head_center", 0.00, "转回正面"),
]


def play(board=None):
    controller_id = secrets.token_hex(12)
    for number, (kind, pause, label) in enumerate(SEQUENCE, start=1):
        print(f"{number}. {label}（{pause:.2f} 秒）", flush=True)
        if board is None:
            continue
        request = Request(
            f"http://{board}:9527/api/cockpit/motion",
            data=json.dumps(dict(controller_id=controller_id, sequence=number, kind=kind)).encode(),
            headers={"Content-Type": "application/json", "X-Duck-Cockpit": "1"},
            method="POST",
        )
        with urlopen(request, timeout=3) as response:
            result = json.load(response)
        if not isinstance(result, dict) or result.get("ok") is not True or result.get("ignored") or result.get("paused"):
            raise RuntimeError(f"控制器未执行「{label}」：{result}")
        time.sleep(pause)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", type=IPv4Address, help="鸭子的局域网 IPv4 地址")
    board = parser.parse_args().board
    if board is None:
        print("离线预览")
    try:
        play(board)
    except HTTPError as exc:
        sys.exit(f"动作序列已中止（HTTP {exc.code}）：{exc.read().decode(errors='replace')}")
    except (URLError, OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"动作序列已中止：{exc}")
    except KeyboardInterrupt:
        sys.exit("已中止后续动作。")
