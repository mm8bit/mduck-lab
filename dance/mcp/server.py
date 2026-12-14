"""小鸭舞蹈工具。只有当前角色发起工具调用，才有对话回合可接收结果。"""
import argparse
from pathlib import Path
import os
import re
import subprocess
import sys
import threading
import time
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
sys.path.insert(0, str(Path(__file__).resolve().parent / "board"))
from duck_body_sequence import Duck, LINE, SIT_ACCEPTED, PreflightFailed, speech_ready


def role_reply(event):
    return {"event": event, "line": LINE, "final": True,
            "reply_instruction": f"工具调用结束。现在用角色原声说出唯一的最终答复：「{LINE}。」说完即结束本轮。"}

def ending_verdict(lines, start):
    """只认同一句台词的音频放行和正常收尾，排除提示音、新对话和中断。"""
    target = frames = complete = False
    for row in lines:
        stamp, _, message = row.partition(" ")
        if not stamp.endswith("Z") or stamp[:-1] < start:
            continue
        if "[app] >> 用户:" in message or "TTS stop: interrupt" in message:
            return "interrupted"
        if "[app] << 助手:" in message:
            words = re.sub(r"[\s，。！？、,.!?…]", "", message.partition("助手:")[2])
            if target and words != LINE.replace("，", ""):
                return "unknown" if frames else "replaced"
            target = words == LINE.replace("，", "")
            frames = complete = False
        elif target:
            if re.search(r"\[audio\] 预缓冲(?:残余)?放行 [1-9][0-9]*帧", message):
                frames = True
            elif "TTS stop: complete" in message:
                complete = True
            elif re.search(r"\[app\] 状态: (?:listening|idle)", message) and complete:
                return "frames" if frames else "text"
    return "unknown"


def observe_ending(board):
    # 两个时间戳均取自板端。较短的日志尾部可绕过旧 Docker 日志中的损坏记录。
    try:
        stamp = subprocess.check_output(board_command(board, "date -u +%Y-%m-%dT%H:%M:%S.%N"),
                                        text=True, timeout=4).strip()
        verdict = "unknown"
        deadline = time.monotonic() + 22
        count = 96
        while time.monotonic() < deadline:
            time.sleep(1)
            res = subprocess.run(board_command(board, f"docker logs --timestamps --tail {count} xgoduck_ai-main-1"),
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=4)
            if res.returncode or "Error grabbing logs" in res.stdout:
                count = max(12, count // 2)
                continue
            verdict = ending_verdict(res.stdout.splitlines(), stamp)
            if verdict != "unknown":
                break
    except (OSError, subprocess.SubprocessError):
        verdict = "unknown"
    messages = {"frames": "本句语音帧已放行并正常结束。", "text": "角色返回了台词，结束前未观察到本句音频放行。",
                "replaced": "台词后出现另一句回复，此前未观察到台词音频放行。",
                "interrupted": "已进入新对话或语音被中断。", "unknown": "本次未取得完整播放证据。"}
    print("收尾核对：" + messages[verdict], file=sys.stderr, flush=True)
    return verdict


def board_host(value):
    """SSH 和 HTTP 每次连接时都使用这个名称，让系统解析当前地址。"""
    host = value.rstrip(".")
    if not host or len(host) > 253 or any(
        not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in host.split(".")
    ):
        raise ValueError("请输入小鸭的主机名、私网 DNS 名称或 IPv4 地址")
    return host


def board_ssh(board, *, tty=False):
    ssh = ["/usr/bin/ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5"]
    if tty:
        ssh.append("-tt")
    if socket := os.environ.get("DUCK_DANCE_SSH_SOCKET"):
        ssh += ["-S", socket]
    return [*ssh, f"arduino@{board_host(board)}"]


def board_command(board, command, *, tty=False):
    if board is None:
        return ["/bin/sh", "-c", command]
    return [*board_ssh(board, tty=tty), command]


def run_board_show(board, on_sitting):
    command = board_command(board, "exec python3 -Bu ~/.local/share/gewu-duck-show/21s/duck_singing_show.py --live", tty=True)
    if board is None:
        folder = "board" if os.getenv("DUCK_DANCE") == "side" else "../turn"
        script = Path(__file__).resolve().parent / folder / "duck_singing_show.py"
        command = [sys.executable, "-Bu", str(script.resolve()), "--live"]
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=sys.stderr, text=True, errors="replace") as proc:
        timeout = threading.Timer(120, proc.terminate)
        hard_timeout = threading.Timer(125, proc.kill)
        hard_timeout.start()
        timeout.start()
        try:
            for line in proc.stdout:
                print(line, end="", file=sys.stderr, flush=True)
                if line.rstrip("\r\n") == SIT_ACCEPTED:
                    on_sitting()
            code = proc.wait()
        finally:
            timeout.cancel()
            hard_timeout.cancel()
    if code == 3:
        raise PreflightFailed("板端开演检查未通过，此次没有起步。")
    if code:
        raise subprocess.CalledProcessError(code, command)


def fresh_encore(board, finished_at):
    # 按板端时间筛选，仅接受上一场退出后新说的口令；不依赖两台机器时钟同步。
    window_ms = min(20000, int((time.monotonic() - finished_at) * 1000))
    if window_ms <= 0:
        return False
    probe = (f"docker logs --tail 180 --since {window_ms}ms xgoduck_ai-main-1 2>&1 | "
             "awk '/\\[app\\] >> 用户:/{last=$0} END{print last}'")
    try:
        result = subprocess.run(board_command(board, probe), capture_output=True, text=True,
                                timeout=4, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ConnectionError("未能读取板端的开场口令。") from exc
    phrase = result.stdout.partition("[app] >> 用户:")[2].partition("(emotion:")[0]
    phrase = re.sub(r"[\s，。！？、,.!?]", "", phrase)
    return bool(re.fullmatch(r"(?:小[鸭呀]){0,2}(?:开演|(?:请|再次|再|开始)?跳(?:一遍)?数鸭子舞?)", phrase))


def add_singing_tools(mcp, board):
    changed = threading.Condition()
    current_id = None
    state = "idle"
    finished_at = None
    reason = ""
    ending_observer = None
    ending_audio = "unknown"
    retried = False
    line_sent = False

    def watch_ending():
        nonlocal ending_observer, ending_audio
        def observe():
            nonlocal ending_audio
            verdict = observe_ending(board)
            with changed:
                if threading.current_thread() is ending_observer:
                    ending_audio = verdict
                    changed.notify_all()
        if ending_observer is None or not ending_observer.is_alive():
            ending_audio = "checking"
            ending_observer = threading.Thread(target=observe, name="duck-ending-audio", daemon=True)
            ending_observer.start()

    def on_sitting():
        nonlocal state
        with changed:
            if state == "running":
                state = "sitting"
                changed.notify_all()

    def run():
        nonlocal state, reason, finished_at
        try:
            run_board_show(board, on_sitting)
            outcome, detail = "seated", ""
        except PreflightFailed as exc:
            outcome, detail = "preflight_failed", str(exc)
        except Exception as exc:
            print(f"板端表演未正常结束：{exc}", file=sys.stderr, flush=True)
            outcome, detail = "failed", "板端表演未正常结束，未确认收尾。"
        with changed:
            finished_at = time.monotonic()
            if state == "sitting" and outcome == "failed":
                outcome, detail = "handed_off", "坐下已接受，交接后的坐姿未确认。"
            state, reason = outcome, detail
            changed.notify_all()

    def progress():
        nonlocal line_sent
        if state == "running":
            return {"event": state, "show_id": current_id,
                    "reply_instruction": "保持安静，立即用此 show_id 调用 duck_performance_status。只要仍在进行就继续查询。"}
        if state in ("sitting", "seated", "handed_off"):
            if line_sent:
                return {"event": state, "show_id": current_id, "reply_instruction": "工具调用已经结束。若尚未说出台词，按刚收到的 line 作最终答复。"}
            line_sent = True
            watch_ending()
            print(f"本场 {current_id} 已交付角色最终台词。", file=sys.stderr, flush=True)
            return {**role_reply(state), "show_id": current_id}
        return {"event": state, "show_id": current_id, "reason": reason,
                "reply_instruction": "说明本次未完成，结束本轮。"}

    @mcp.tool()
    def duck_perform() -> dict:
        """用户明确说「跳数鸭子」「开始跳数鸭子」或「开演」时，调用一次，播放本地《数鸭子》清唱并同步跳舞。询问节目情况时只回答问题。用 show_id 查询进度。"""
        nonlocal current_id, state, ending_audio, ending_observer, retried, line_sent, finished_at
        with changed:
            if state in ("running", "sitting"):
                return progress()
            previous_id, ended = current_id, finished_at
        try:
            encore = ended is None or fresh_encore(board, ended)
        except ConnectionError as exc:
            return {"event": "board_unavailable", "reason": str(exc),
                    "reply_instruction": "告诉用户小鸭的演出连接中断，请检查舞蹈服务连接。"}
        with changed:
            if current_id != previous_id or state in ("running", "sitting"):
                return progress()
            if not encore:
                return {"event": "awaiting_command", "reply_instruction":
                        "本次没有开场。请等用户再说「跳数鸭子」，不要宣称正在表演。"}
            current_id, state, finished_at = uuid4().hex, "running", None
            ending_observer, ending_audio, retried = None, "unknown", False
            line_sent = False
            try:
                threading.Thread(target=run, name="duck-show", daemon=True).start()
            except RuntimeError:
                current_id, state, finished_at = previous_id, "failed", time.monotonic()
                raise
            return progress()

    @mcp.tool()
    def duck_performance_status(show_id: str) -> dict:
        """查询本场，running 时继续查。收到 line 立即结束工具调用，用自己的声音将 line 作为本轮唯一最终答复。"""
        with changed:
            if not current_id or show_id != current_id:
                raise ValueError("场次编号不匹配")
            changed.wait_for(lambda: state != "running" or current_id != show_id, timeout=3)
            if show_id != current_id:
                raise ValueError("该场预检失败，场次已更换")
            return progress()

    @mcp.tool()
    def duck_check_ending(show_id: str) -> dict:
        """仅在用户另行要求核对上一场播放记录时使用。舞蹈收尾由后台核对。"""
        nonlocal retried
        with changed:
            if show_id != current_id or state not in ("sitting", "seated", "handed_off") or ending_observer is None:
                raise ValueError("当前没有可核对的本场收尾")
            if ending_audio == "text" and not retried and finished_at is not None and time.monotonic() - finished_at < 20:
                retried = True
                watch_ending()
                return {**role_reply("retry"), "show_id": current_id}
            if ending_audio == "checking":
                return {"event": "checking", "final": True, "reply_instruction": "后台已接管核对，结束工具调用。若尚未说出刚收到的 line，请将它作为唯一最终答复。"}
            return {"event": ending_audio, "reply_instruction": "结束本轮，无需再说话。"}

    @mcp.tool()
    def duck_repeat_ending() -> dict:
        """用户单独说「台词」「补说台词」或「再说一遍收尾台词」时调用。用角色原声说 line，完全不发动作。"""
        with changed:
            if state in ("running", "sitting"):
                raise ValueError("清唱或动作仍在进行，请等表演结束")
            speech_ready(Duck(board or "127.0.0.1"))
            watch_ending()
            return role_reply("repeat_ending")



if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("board", nargs="?", type=board_host)
    parser.add_argument("--local", action="store_true")
    args = parser.parse_args()
    if args.local == bool(args.board):
        parser.error("指定 --local 或小鸭主机名")
    mcp = FastMCP("Duck performance")
    add_singing_tools(mcp, args.board)
    mcp.run(transport="stdio")
