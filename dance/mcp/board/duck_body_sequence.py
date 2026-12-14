"""XGO Duck 21 秒小表演，坐下后说台词。省略 --board 时只预览。"""

import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import secrets
import sys
import time
from ipaddress import IPv4Address
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if __package__:
    from .duck_greeting import SEQUENCE as GREETING
else:
    from duck_greeting import SEQUENCE as GREETING


# twist 的三个分量依次为前进速度、侧移速度（m/s）、转身角速度（rad/s）。
FORWARD = [0.10, 0.0, 0.0]
WALK_LEFT = [0.06, 0.0, 0.35]
FORWARD_SECONDS = 2.0
# 清唱秒数与侧移速度（m/s），相邻点之间线性过渡。正值向左。
SIDE_STEPS = (
    (4.0, 0.0), (4.4, 0.12), (5.4, 0.12), (6.0, -0.12),
    (8.2, -0.12), (8.8, 0.12), (9.8, 0.12), (10.2, 0.0),
)
GREETING_AT = (11.0, 12.5, 13.3, 14.5, 16.2, 17.0, 18.3)
SIT_AT = 21.0
LINE = "嘎，累死鸭了"
SIT_ACCEPTED = "收尾：控制器已接受坐下指令。"
SIT_SECONDS = 1.5
POLL = 0.10
DRIVE_LEASE = 0.4
FEEDBACK_LIMIT_MS = 150  # 原控制器的反馈保护阈值。
# 坐下策略要求两条腿与四个头颈关节就绪，张嘴另外使用 34 号。
SHOW_JOINTS = {*range(10, 15), *range(20, 25), *range(30, 35)}


def side_step_twist(song_time, held_for):
    for (begin, left), (end, right) in zip(SIDE_STEPS, SIDE_STEPS[1:]):
        if begin <= song_time < end:
            velocity = left + (right - left) * (song_time - begin) / (end - begin)
            # 起步或跌倒恢复后重新取得摇杆时，从零逐渐加速。
            limit = max(0.0, held_for) * 0.30
            return [0.0, max(-limit, min(limit, velocity)), 0.0]
    return [0.0, 0.0, 0.0]


class FallDetected(RuntimeError):
    pass


class PreflightFailed(RuntimeError):
    """表演尚未发送任何动作。"""


class MotionRejected(RuntimeError):
    pass


class ForwardBlocked(MotionRejected):
    """ToF 拦下前进；只有同时确认跌倒且恢复后重新测得净空，才可继续。"""


def feedback_details(state):
    interval = state.get("receive_interval_ms") or {}
    def ms(value):
        return f"{value:.1f} ms" if isinstance(value, (int, float)) else "未知"

    return (f"反馈年龄 {ms(state.get('feedback_age_ms'))}，近 1000 帧最长间隔 "
            f"{ms(interval.get('max'))}，累计跳号 {state.get('sequence_gaps')}，"
            f"坏帧 {state.get('bad_frames')}，MCU 上报丢弃 {state.get('mcu_report_drops')}，"
            f"MCU 超周期 {state.get('mcu_overruns')}。")


class Duck:
    def __init__(self, board):
        self.base = f"http://{board}:9527"
        self.controller_id = secrets.token_hex(12)
        self.sequence = 0
        self.recovery_count = None
        self.paused = 0.0

    def show_time(self):
        return time.monotonic() - self.paused

    def request(self, path, body=None):
        req = Request(self.base + path)
        if body is not None:
            req.data = json.dumps(body).encode()
            req.add_header("Content-Type", "application/json")
            header = "X-Device-Test" if path.startswith("/api/media/") else "X-Duck-Cockpit"
            req.add_header(header, "1")
        try:
            with urlopen(req, timeout=15 if path.startswith("/api/media/") else 2) as response:
                result = json.load(response)
        except HTTPError as exc:
            detail = exc.read().decode(errors="replace")
            try:
                error_body = json.loads(detail)
                if isinstance(error_body, dict) and isinstance(error_body.get("detail"), str):
                    detail = error_body["detail"]
            except ValueError:
                pass
            if (path == "/api/cockpit/motion" and exc.code == 400
                    and any(hint in detail for hint in ("保持扭矩", "STM32", "feedback"))):
                try:
                    details = feedback_details(self.request("/api/status"))
                except (OSError, ValueError, RuntimeError):
                    details = "未能读取拒绝后的反馈快照。"
                raise RuntimeError(f"{detail} {details}") from exc
            # 控制器的跌倒保护可能先撤销摇杆，下一次续令才收到超时。
            if (exc.code == 400 and path == "/api/cockpit/motion"
                    and any(msg in detail for msg in ("Joystick timed out", "正在起身或恢复姿态", "趴倒、倾斜"))):
                raise MotionRejected(detail) from exc
            raise RuntimeError(f"HTTP {exc.code}：{detail}") from exc
        if not isinstance(result, dict):
            raise ValueError("控制器返回了未知格式的数据")
        return result

    def send(self, kind, twist=None):
        self.sequence += 1
        command = dict(controller_id=self.controller_id, sequence=self.sequence, kind=kind)
        if twist is not None:
            command["twist"] = twist
        reply = self.request("/api/cockpit/motion", command)
        if reply.get("forward_blocked"):
            raise ForwardBlocked("控制器报告前方受阻")
        if reply.get("ok") is not True or reply.get("paused") or reply.get("ignored"):
            raise RuntimeError(f"控制器未执行 {kind}：{reply}")

    def status(self, *, inspect_recovery=False, allow_pick=False):
        state = self.request("/api/status")
        if state["fault_hold"] or not state["control_ready"]:
            reason = state.get("last_error") or "控制反馈未就绪"
            raise RuntimeError(f"{reason}。{feedback_details(state)}")
        if state["mode"] != "policy" or state["roller"]["enabled"]:
            raise RuntimeError("请先在驾驶舱选择普通步行平衡模式并让鸭子站稳")
        if (state.get("enabled") is not True or state["battery"]["low"] or state.get("mcu_watchdog")):
            raise RuntimeError("运动反馈、姿态或供电状态不满足动作条件")
        missing = sorted(SHOW_JOINTS.difference(state.get("servo_ids", ())))
        if missing:
            raise RuntimeError(f"动作所需的舵机缺少位置反馈：{missing}")
        if (state.get("imu_ok") is not True or state.get("bridge_recovery")
                or not 0 <= state["mcu_command_age_us"] <= 150000):
            raise RuntimeError("IMU 或 STM32 指令反馈异常")
        if (state["input_source"] != "web" or any(state["command"])
                or (state["pick"]["active"] and not allow_pick)
                or any(state[name]["active"] for name in ("roulade", "left_kick", "right_kick"))):
            raise RuntimeError("其他控制输入或动作正在运行")
        recovery = state["recovery"]
        if recovery["phase"] not in ("walk", "default_pose", "getup"):
            raise RuntimeError(f"未知姿态恢复阶段：{recovery['phase']}")
        if self.recovery_count is not None and recovery["transitions"] < self.recovery_count:
            raise RuntimeError("控制器恢复计数已重置，请重新检查设备")
        if not inspect_recovery:
            if self.recovery_count is None and recovery["phase"] != "walk":
                raise RuntimeError("请等小鸭站稳后再开始表演")
            if self.recovery_count is not None and (recovery["phase"] != "walk"
                    or recovery["transitions"] > self.recovery_count):
                raise FallDetected("控制器检测到跌倒恢复")
        return state

    def perform(self, action, *args, **kwargs):
        while True:
            try:
                return action(*args, **kwargs)
            except (FallDetected, MotionRejected) as exc:
                # 无跌倒证据的拒绝、断网和显式取消都不能重启运动。
                self.wait_for_recovery(exc)
                # 恢复流程已确认连续站稳，抵扣本来就在执行的站稳等待。
                if action == self.wait_pose and args == ("idle",) and kwargs.get("hold", 0) <= 1.1:
                    return

    def wait_for_recovery(self, cause):
        start = time.monotonic()
        confirmed = False
        stable_since = None
        last_transition = self.recovery_count
        while time.monotonic() - start < 20:
            state = self.status(inspect_recovery=True)
            recovery = state["recovery"]
            guard = state.get("obstacle_avoidance", {})
            if recovery["transitions"] != last_transition:
                stable_since = None
                last_transition = recovery["transitions"]
            if self.recovery_count is None:
                raise cause
            if recovery["phase"] != "walk" or recovery["transitions"] > self.recovery_count:
                if not confirmed:
                    print("检测到跌倒，暂停表演计时，等待小鸭自行起身。", flush=True)
                confirmed = True
            if not confirmed and time.monotonic() - start >= DRIVE_LEASE:
                raise cause
            # 趴下时前向测距可能对着地面，只在重新站稳后判定净空。
            angle = recovery["angle_deg"]
            if (confirmed and recovery["phase"] == "walk" and angle is not None and 0 <= angle < 15
                    and state["sitstand"]["phase"] == "idle" and not state["action_preparation"]["active"]):
                now = time.monotonic()
                if stable_since is None:
                    stable_since = now
                if now - stable_since >= 1.1:
                    if guard.get("forward_ready") is False:
                        raise RuntimeError(guard.get("blocking_reason") or "站稳后前方受阻")
                    if isinstance(cause, ForwardBlocked) and not (
                            guard.get("available") is True and guard.get("forward_ready") is True):
                        raise RuntimeError("站稳后尚未重新测得前方净空")
                    self.recovery_count = recovery["transitions"]
                    self.paused += now - start
                    print(f"已站稳，继续表演（本次暂停 {now - start:.1f} 秒）。", flush=True)
                    return
            else:
                stable_since = None
            time.sleep(POLL)
        raise RuntimeError("20 秒内未确认起身站稳，已结束表演")

    def opening_pick(self):
        self.send("pick")
        deadline = time.monotonic() + 10
        progress = 0.0
        while time.monotonic() < deadline:
            state = self.status(allow_pick=True)
            pending, pick = state["action_preparation"], state["pick"]
            if state["sitstand"]["phase"] != "idle" or (pending["active"] and pending["action"] != "pick"):
                raise RuntimeError("叼取被其他动作打断")
            if pick["active"]:
                if pick["phi"] < progress:
                    raise RuntimeError("叼取进度已重置")
                progress = pick["phi"]
            elif not pending["active"]:
                if progress < 0.95 or state.get("last_error"):
                    raise RuntimeError("未观察到完整的叼取动作，清唱未启动")
                return
            time.sleep(POLL)
        raise RuntimeError("叼取动作超时，清唱未启动")

    def travel(self, twist, end):
        began = self.show_time()
        if began >= end:
            return
        kind = "begin"
        try:
            while True:
                sent = time.monotonic()
                now = self.show_time()
                command = twist(now, now - began) if callable(twist) else twist
                self.send(kind, command)
                if time.monotonic() - sent >= DRIVE_LEASE:
                    raise RuntimeError("摇杆指令往返达到 0.4 秒，无法确认连续控制")
                time.sleep(max(0, min(sent + POLL - time.monotonic(), end - self.show_time())))
                if self.show_time() >= end:
                    break
                kind = "drive"
        finally:
            # 也覆盖 begin 已送达、但其 HTTP 回复丢失的情况。只释放本脚本的摇杆。
            self.send("release")

    def wait_pose(self, phase, *, previous=None, hold=0.0):
        deadline = time.monotonic() + hold + 5.0
        since = None
        while time.monotonic() < deadline:
            state = self.status()
            current = state["sitstand"]["phase"]
            pending = state["action_preparation"]
            if pending["active"] and pending["action"] != phase:
                raise RuntimeError(f"出现意外的待执行动作：{pending['action']}")
            if current != phase and (current != previous or since is not None):
                raise RuntimeError(f"等待 {phase} 时坐站状态变为 {current}")
            ready = current == phase and not pending["active"]
            if phase == "idle":
                angle = state["recovery"]["angle_deg"]
                ready = ready and angle is not None and 0 <= angle < 15
            if ready:
                now = time.monotonic()
                if since is None:
                    since = now
                if now - since >= hold:
                    return state
            else:
                since = None
            time.sleep(POLL)
        raise RuntimeError(f"等待坐站状态 {phase} 超时")


def speech_ready(duck):
    state = duck.request("/api/voice/status")
    if (not state.get("running") or not state.get("enabled") or not state.get("bound")
            or not state.get("cloud_connected") or not state.get("audio_ready")
            or state.get("media_busy") or not state.get("volume")):
        raise RuntimeError("小鸭的角色对话或扬声器尚未就绪")


def preflight(duck):
    speech_ready(duck)
    state = duck.wait_pose("idle", hold=1.1)
    gap = (state.get("receive_interval_ms") or {}).get("max")
    if not isinstance(gap, (int, float)) or not math.isfinite(gap) or gap <= 0:
        raise RuntimeError("无法核验最近的 STM32 反馈间隔，本次未起步。")
    if gap >= FEEDBACK_LIMIT_MS:
        raise RuntimeError(f"近期反馈间隔已达到保护阈值，本次未起步。{feedback_details(state)}")
    guard = state.get("obstacle_avoidance", {})
    if guard.get("forward_ready") is False:
        raise RuntimeError(guard.get("blocking_reason") or "前进受阻")
    print("就绪：运动反馈和小鸭原声对话已就绪，"
          f"前方避障状态 {guard.get('state', '未知')}。", flush=True)
    return state["recovery"]["transitions"]


def play(board, *, duck=None, start_audio=None, finish_audio=None):
    if duck is None and board:
        duck = Duck(board)
    if duck:
        try:
            duck.recovery_count = preflight(duck)
        except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
            raise PreflightFailed(f"开演检查未通过，尚未发动作。{exc}") from exc
    print("开场：先叼东西，完成后进入清唱动作。", flush=True)
    if duck:
        duck.perform(duck.opening_pick)
        duck.perform(duck.wait_pose, "idle", hold=1.1)
        duck.paused = 0.0  # 清唱从这里重新计时，开场恢复用时不计入舞段。
    start = start_audio() if start_audio else time.monotonic()

    def cue(at, label):
        if duck:
            while duck.show_time() < start + at:
                duck.perform(duck.status)
                time.sleep(max(0, min(0.2, start + at - duck.show_time())))
            # 动作可能间隔数秒，按下一个按钮前重新确认控制权与姿态。
            duck.perform(duck.wait_pose, "idle")
            if duck.show_time() - (start + at) > 0.4:
                raise RuntimeError(f"错过 {at:g} 秒动作，已停止表演")
        print(f"{at:4.1f} 秒  {label}", flush=True)

    cue(0.0, "向前走 2 秒，停稳")
    if duck:
        duck.perform(duck.travel, FORWARD, duck.show_time() + FORWARD_SECONDS)
        duck.perform(duck.wait_pose, "idle", hold=1.1)
    cue(SIDE_STEPS[0][0], "连续侧移：向左走、换向右走、再向左走，减速停稳")
    if duck:
        def side_step(now, held_for):
            return side_step_twist(now - start, held_for)
        duck.perform(duck.travel, side_step, start + SIDE_STEPS[-1][0])
        duck.perform(duck.wait_pose, "idle", hold=.65)
    for at, (kind, _, label) in zip(GREETING_AT, GREETING):
        walk = kind in ("head_left", "head_right", "head_center")
        cue(at, label + ("，向前走一小段左弧线" if walk else ""))
        if duck:
            duck.perform(duck.send, kind)
            if walk:
                duck.perform(duck.travel, WALK_LEFT, duck.show_time() + .45)
                duck.perform(duck.wait_pose, "idle", hold=.65)
            else:
                duck.perform(duck.wait_pose, "idle")
    for at, kind, label in ((19.6, "mouth_open", "面向正前方张嘴"),
                            (20.1, "mouth_close", "合嘴，收势")):
        cue(at, label)
        if duck:
            duck.perform(duck.send, kind)
            duck.perform(duck.wait_pose, "idle")
    cue(SIT_AT, "收势，等待清唱播完" if finish_audio else "坐下")
    if duck:
        if finish_audio:
            finish_audio()
            duck.perform(duck.wait_pose, "idle", hold=1.1)
            print("清唱已结束，确认连续站稳，坐下。", flush=True)
        duck.perform(duck.send, "sit")
        print(SIT_ACCEPTED, flush=True)
        # 控制器已接手。此处只读坐姿，观察失败也不能重发坐下。
        duck.wait_pose("sit", previous="idle", hold=SIT_SECONDS)
    print("坐姿保持已完成。" if duck else f"坐下时由角色说「{LINE}」", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="默认只打印编舞。--check 只读检查小鸭状态。")
    parser.add_argument("--check", type=IPv4Address, metavar="IP")
    args = parser.parse_args()
    if args.check:
        preflight(Duck(args.check))
    else:
        play(None)
