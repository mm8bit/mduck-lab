# 《数鸭子》板端演出

两版共用 [21.25 秒清唱](mcp/board/counting-ducks.wav)。在仓库根目录执行。预演只打印动作，不发指令。

| 版本 | 预演命令 | 差异 |
| --- | --- | --- |
| 默认 [短左转](turn/duck_body_sequence.py) | `python3 dance/turn/duck_body_sequence.py` | 历史现场验收过的编舞。第 4、5.6、7.2、8.8 秒各向左转 0.45 秒 |
| 实验 [侧移](mcp/board/duck_body_sequence.py) | `python3 dance/mcp/board/duck_body_sequence.py` | 第 4 至 10.2 秒连续左、右、左横移，峰值 0.12 m/s。横移幅度仍需现场确认 |

## 真机运行

保留整个 dance 目录结构，复制到小鸭 Linux 板的可写目录。先确认官方驾驶舱运行、USB 声卡可用、角色已绑定且语音服务在线。用运行音频服务的普通用户执行。需要 mpv、PipeWire 和原有扬声器节点文件。第一组命令只检查环境和状态。

```bash
command -v mpv
test -s ~/ArduinoApps/xgoduck_ai/data/netease-cli/output-node && echo '音频节点文件存在'
(cd dance/mcp/board && sha256sum -c ../board.sha256)
python3 dance/turn/duck_body_sequence.py --check 127.0.0.1
```

检查失败时先处理提示。小鸭需已标定、站稳，前方和两侧留足平地，旁人避开，停止其他动作程序。以下命令会让小鸭实际移动。一次只选一条，默认选第一条。

```bash
python3 dance/turn/duck_singing_show.py --live
# 或选实验版
# python3 dance/mcp/board/duck_singing_show.py --live
```

先叼取，再按 mpv 实际播放时间起步。直走 2 秒，接转向或侧移。第 11 秒起配合转头、张嘴和短弧线，唱完站稳再坐下。直接运行只负责清唱和动作。结尾「嘎，累死鸭了」由已连接的角色说，出现文字不代表实际播声。

## 接入 MCP（可选）

在板端仓库根目录运行以下命令，用支持 stdio 的 MCP 客户端启动最后一行。首次安装依赖需要联网。客户端负责接入角色，仓库不含账号、令牌或独立云端桥接配置。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r dance/mcp/requirements.txt
.venv/bin/python dance/mcp/server.py --local
```

默认调用短左转版。启动 MCP 前设置 `export DUCK_DANCE=side` 可切换实验版。启动服务本身不会移动，调用 `duck_perform` 会真机执行。用返回的 show_id 调用 `duck_performance_status` 查看进度。角色收到最终台词后直接说完结束。

## 修改动作

[编舞](turn/duck_body_sequence.py) 通过 GET /api/status 读取姿态、反馈和恢复状态，向 POST /api/cockpit/motion 发送动作，携带 X-Duck-Cockpit: 1。twist 依次为前进速度、侧移速度（m/s）及转向角速度（rad/s）。begin 起步，约每 100 ms 用 drive 续发，release 释放摇杆。保留反馈检查、超时和释放逻辑。

本仓库整理了脚本入口、音频路径和演出锁。历史验收针对原编舞，整理版与当前上游组合尚未重新上机验收。
