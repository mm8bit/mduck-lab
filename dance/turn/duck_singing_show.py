"""在小鸭自己的舞蹈目录运行清唱与 21 秒动作，使用现有 PipeWire 扬声器。"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time

from duck_body_sequence import Duck, PreflightFailed, play

ROOT = Path(__file__).resolve().parent
SONG = ROOT.parent / "mcp" / "board" / "counting-ducks.wav"
SHA256 = "2879749f4239f1d2594e4eab3dd458c25713d22d4a4febc646a2a361ffe53952"
DURATION = 21.25


class Song:
    def __init__(self, directory):
        self.socket = str(Path(directory) / "mpv.sock")
        self.process = None
        self.origin = None
        self.paused = 0.

    def command(self, *args):
        with socket.socket(socket.AF_UNIX) as channel:
            channel.settimeout(.35)
            channel.connect(self.socket)
            channel.sendall(json.dumps({"command": args, "request_id": 1}).encode() + b"\n")
            with channel.makefile("rb") as stream:
                for line in stream:
                    reply = json.loads(line)
                    if reply.get("request_id") == 1:
                        if reply["error"] != "success":
                            raise RuntimeError(f"播放器拒绝请求：{reply['error']}")
                        return reply.get("data")
        raise RuntimeError("播放器连接已中断")

    def start(self):
        if hashlib.sha256(SONG.read_bytes()).hexdigest() != SHA256:
            raise RuntimeError("本地清唱文件与已核验的 21.25 秒原件不符")
        node = (Path.home() / "ArduinoApps/xgoduck_ai/data/netease-cli/output-node").read_text().strip()
        if not re.fullmatch(r"alsa_output\.[a-zA-Z0-9_.-]+", node):
            raise RuntimeError("无法确认小鸭扬声器的 PipeWire 节点")
        self.process = subprocess.Popen([
            "mpv", "--no-config", "--no-video", "--no-input-terminal", "--ao=pipewire",
            "--audio-fallback-to-null=no", "--msg-level=all=warn", "--volume=70",
            f"--audio-device=pipewire/{node}", f"--input-ipc-server={self.socket}", str(SONG)
        ], stdin=subprocess.DEVNULL, stdout=sys.stderr)
        deadline = time.monotonic() + 4
        while self.process.poll() is None and time.monotonic() < deadline:
            if os.path.exists(self.socket):
                try:
                    output = self.command("get_property", "audio-out-params")
                    pos = self.command("get_property", "playback-time")
                except (FileNotFoundError, ConnectionRefusedError, RuntimeError):
                    pass
                else:
                    if output and isinstance(pos, (float, int)) and pos > 0:
                        if pos > .35:
                            raise RuntimeError("错过清唱开头，已取消起步")
                        self.origin = time.monotonic() - pos
                        print(f"清唱已起播，播放器进度 {pos:.3f} 秒", flush=True)
                        return self.origin
            time.sleep(.015)
        raise RuntimeError("未确认小鸭扬声器开始播放清唱，已取消起步")

    def check(self):
        if self.origin is None:
            return
        code = self.process.poll()
        if code is not None and (code or time.monotonic()-self.origin-self.paused < DURATION-.35):
            raise RuntimeError(f"清唱提前退出（{code}）")

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


class SingingDuck(Duck):
    def __init__(self, song):
        super().__init__("127.0.0.1")
        self.song = song

    def request(self, path, body=None):
        if not (body and body.get("kind") == "release"):
            self.song.check()
        return super().request(path, body)

    def wait_for_recovery(self, cause):
        if self.song.process is None or self.song.process.poll() is not None:
            return super().wait_for_recovery(cause)
        self.song.command("set_property", "pause", True)
        start = time.monotonic()
        super().wait_for_recovery(cause)
        self.song.paused += time.monotonic()-start
        self.song.command("set_property", "pause", False)


def run():
    with (ROOT.parent / "mcp" / "board" / ".performance.lock").open("a") as lock, tempfile.TemporaryDirectory() as directory:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with contextlib.closing(Song(directory)) as song:
            duck = SingingDuck(song)
            def finish_audio():
                while song.process.poll() is None:
                    duck.perform(duck.status)
                    if duck.show_time() - song.origin > DURATION + 2:
                        raise RuntimeError("未确认清唱播放完毕")
                    time.sleep(.05)
                song.check()

            play("127.0.0.1", duck=duck, start_audio=song.start, finish_audio=finish_audio)
            print("清唱正常结束，坐姿已确认。", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.parse_args()
    def stop(signum, frame):
        raise KeyboardInterrupt
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    try:
        run()
    except PreflightFailed as exc:
        print(exc, file=sys.stderr)
        sys.exit(3)
