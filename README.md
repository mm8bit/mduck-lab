# mduck-lab · 小鸭视觉与唱跳

小鸭已运行 XGO Duck AI 时，电脑和小鸭连同一局域网即可。无需刷机。以下命令从仓库根目录执行，使用 Python 3.9+。

## 拍一张照片

把第一行换成驾驶舱地址里的 IP 或主机名。状态查询和拍照只用 Python 标准库。

```bash
DUCK=mduck.local
python3 vision/camera.py "$DUCK" status
python3 vision/camera.py "$DUCK" photo --out duck.jpg
```

打开当前目录的 `duck.jpg` 就能看见机载画面。程序会自动开启相机，退出时只关闭自己开启的采集。

## 看实时画面

在有桌面的电脑上运行，按 Q 或 Esc 退出。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install opencv-python numpy
.venv/bin/python vision/camera.py "$DUCK" preview
```

## 预演《数鸭子》

以下命令只打印时间轴，不连接机器人。第一条是四次短左转，第二条是连续左右侧移。

```bash
python3 dance/turn/duck_body_sequence.py
python3 dance/mcp/board/duck_body_sequence.py
```

[视觉接口与 Python 示例](vision/README.md) · [板端唱跳与 MCP 启动](dance/README.md) · [相机采集源码](tools/device-test/server.py) · [运动入口](python/main.py)

底座来自 LuwuDynamics/xgoduck_runtime_arduino 0.3.10（6186a14）。原始运行代码和提交历史保留。首次装机或迁移设备请先看[原版中文部署说明](README_CN.md)。原版安装包只含上游功能，新增示例直接运行本仓库源码。
