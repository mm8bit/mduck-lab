"""XGO Duck camera example. Python 3.9+, no motor commands."""
import argparse
import json
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class Camera:
    def __init__(self, host, port=9527):
        self.base = f"http://{host}:{port}/api/media/"

    def request(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        headers = {} if data is None else {"Content-Type": "application/json", "X-Device-Test": "1"}
        with urlopen(Request(self.base + path, data, headers), timeout=9) as response:
            return json.load(response)

    def status(self):
        return self.request("status")["camera"]

    @contextmanager
    def opened(self):
        started = not self.status()["running"]
        if started:
            self.request("camera/start", {})
        try:
            yield self
        finally:
            if started:
                self.request("camera/stop", {})

    def frame(self, after=None):
        path = "camera/frame"
        if after is not None:
            path += f"?preview=1&after={int(after)}&wait=1000"
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            try:
                with urlopen(self.base + path, timeout=4) as response:
                    if response.status == 200:
                        data = response.read()
                        if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
                            raise ValueError("返回内容不是完整 JPEG")
                        return data, int(response.headers.get("X-Frame-Seq", 0))
            except HTTPError as error:
                if error.code != 503:
                    raise
                error.close()
            time.sleep(0.1)
        raise TimeoutError(f"等待图像超时，检查 USB 摄像头。当前状态 {self.status()}")


def main():
    parser = argparse.ArgumentParser(description="读取小鸭机载摄像头")
    parser.add_argument("host", help="主机名或 IPv4 地址，不含 http://")
    parser.add_argument("action", choices=["status", "photo", "preview"])
    parser.add_argument("--out", type=Path, default=Path("duck.jpg"))
    parser.add_argument("--port", type=int, default=9527)
    args = parser.parse_args()
    camera = Camera(args.host, args.port)
    if args.action == "status":
        print(json.dumps(camera.status(), ensure_ascii=False, indent=2))
        return
    if args.action == "preview":
        try:
            import cv2
            import numpy as np
        except ImportError:
            parser.error("预览需要 python3 -m pip install opencv-python numpy")
    with camera.opened():
        if args.action == "photo":
            jpeg, seq = camera.frame()
            args.out.write_bytes(jpeg)
            print(f"帧 {seq} · {len(jpeg)} 字节 · {args.out.resolve()}")
            return
        seq = 0
        try:
            while True:
                data, seq = camera.frame(seq)
                image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
                if image is None:
                    raise ValueError("JPEG 解码失败")
                cv2.imshow("Duck | Q to exit", image)
                if cv2.waitKey(1) & 255 in (27, ord("q")):
                    break
        finally:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(f"相机调用失败，请核对地址、9527 端口和媒体服务。{exc}")
