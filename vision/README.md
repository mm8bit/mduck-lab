# 小鸭视觉接口

电脑访问 `http://小鸭IP:9527`，在板端运行可用 `127.0.0.1`。先确认能打开驾驶舱，USB 摄像头已接入。请只在可信局域网使用。取图不需要绑定云端模型，也不控制舵机。

## 在自己的程序里取图

从仓库根目录运行下列 Python 代码。将 `mduck.local` 换成实际地址。第一个请求获取完整 JPEG，第二个请求等下一张预览帧。

```python
from pathlib import Path
from vision.camera import Camera

camera = Camera("mduck.local")
print(camera.status())
with camera.opened():
    jpeg, seq = camera.frame()
    Path("duck.jpg").write_bytes(jpeg)
    frame, next_seq = camera.frame(after=seq)
    print(seq, next_seq, len(frame))
```

[完整命令行示例](camera.py) 的 preview 分支用 OpenCV 解码为 BGR 数组，可在 imshow 前加入识别算法。拍照会覆盖同名文件。示例不上传画面。

## HTTP 速查

以下路径都以 `/api/media` 开头。POST 使用 JSON 和请求头 `X-Device-Test: 1`，网页发起时需同源。GET 不会自动开相机。

| 方法 | 路径后缀 | 用法 |
| --- | --- | --- |
| GET | /status | 读取 camera.running、camera.ready 和错误信息 |
| POST | /camera/start | 发送 `{}`，等出图 |
| GET | /camera/frame | 返回 JPEG 与 X-Frame-Seq 帧号 |
| GET | /camera/frame?preview=1&after=42&wait=1000 | 等待帧号大于 42 的图，等待时间为毫秒 |
| GET | /camera/stream | MJPEG 连续流，先开启相机 |
| POST | /camera/light | 相机出图后发送 `{"enabled":true}` 或 `{"enabled":false}` |
| POST | /camera/stop | 发送 `{}`，会影响其他观看者 |

单人调试时也可直接用 curl。启动后等待 ready 为 true 再取图，若未就绪可重试。多人共用时优先使用 Python 方式。

```bash
BASE=http://mduck.local:9527/api/media
curl -fsS -H 'X-Device-Test: 1' -H 'Content-Type: application/json' -d '{}' "$BASE/camera/start"
curl -fsS "$BASE/status"
curl -fsS --retry 4 "$BASE/camera/frame" -o duck.jpg
curl -fsS -H 'X-Device-Test: 1' -H 'Content-Type: application/json' -d '{}' "$BASE/camera/stop"
```

## 画面不出来时

- 连接失败先核对 IP。主机名无法解析时直接填 IP。9527 转发到板端 9528，可在板端运行 `systemctl --user status duck-device-test.service` 检查后台。
- 403 检查 POST 请求头和同源限制。503 表示尚未出图或采集未启动。204 表示等待期内没有新帧。429 时关闭多余预览页。
- 默认请求 640×480、30 fps，网页预览上限 15 fps。实际效果取决于 USB 连接和设备。关灯且无人观看约 20 秒后相机会自动释放。
- 没有真机时运行 `python3 vision/test_camera.py`，用本机模拟服务验证请求、重试和清理。模拟数据仅验证传输流程。

## 视觉问答入口

已接入支持视觉能力的语音服务时，角色可调用 MCP 工具 `self.camera.take_photo`，参数示例为 `{"question":"桌上有什么？"}`。该工具把照片和问题发到服务端，地址与令牌由 MCP 初始化的 capabilities.vision 下发。它与上面的本地取图分开。

[网页调用](../assets/media-camera.js) · [9527 代理](../python/media_proxy.py) · [USB 采集](../tools/device-test/server.py) · [板端拍照](../python/voice_media.py) · [模型请求](../python/vendor/luwu_os/apps/voice_chat/vision.py)
