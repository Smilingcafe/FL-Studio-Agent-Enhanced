# FL Studio Agent 增强版 · Windows

上游 origami-research/fl-studio-agent 1011be85d8c843b46d5f0d3c8211a63dd21d973c。本仓库以增强分支 feat/vst3-offline 为基础。
本版保留上游实时服务，另外注册一个独立的离线 MCP。Rtur2003/FL-MCP 6ff7b1c7658881e5b43b70d278d69126778e8c6e 的命令构造、响度和真峰值估计代码在 offline/fl_parts.py，授权在 offline/FL-MCP-LICENSE。没有整包合并两套同名 fl_mcp，也没有开启桌面控制或修改渲染注册表。两个进程分别使用 MCP 2 和 MCP 1。

## 在 Windows 配置

1. 安装 uv、Codex CLI 和可保存项目的 FL Studio 2026。按上游 SETUP.md 和 install.ps1 的 Windows 要求准备 loopMIDI 与 FLMCP Req、FLMCP Res 端口。先运行一次 FL 再关闭。备份已有控制器设置和测试工程。
2. 在解压后的根目录打开 PowerShell。把 offline/plugins.example.json 复制为 plugins.json，仅保留机器上实际存在、已授权且信任的 VST3，填写绝对路径。若只需工程导出，省略 -PluginMap 参数。请用专用工作目录，仅处理可信的工程、快照与插件。子进程用于崩溃隔离，仍具有本机用户权限。
3. 根据安装位置调整下面两个路径。首次配置加 -InstallBridge 会执行上游控制器/桥接安装并下载依赖，已有同版本桥接可以省略。脚本注册两个用户级 MCP，不要并行启用另一套 FL 写入服务。

```powershell
.\offline\setup.ps1 -FLExe 'C:\Program Files\Image-Line\FL Studio 2026\FL64.exe' -Work 'D:\FL-Work' -PluginMap .\plugins.json -InstallBridge
codex mcp list
.\offline\.venv\Scripts\python.exe .\offline\verify_windows.py --alias surge
```

若配置名与已有服务重复，先检查 codex mcp list。可通过 codex mcp remove fl-live-enhanced 和 codex mcp remove fl-offline 取消注册。保留解压目录，注册使用绝对路径。修改白名单后需重新运行配置并重启 Codex。避免直接使用 uvx 的正式版命令覆盖增强版。

## 一次验收

打开安装器创建的 FLMCP Agent.flp，确认 Bridge 正常，手动加载待测 VST3，放入 8 小节有声 MIDI。停止播放。先在实时 MCP 的 run 中检查参数。以下代码仅在通道名匹配、控制已确认时使用。

```python
inst = fl.channel("Surge XT")
print(inst.params("cutoff", limit=16))
# 效果器示例
# fx = fl.mixer[1].effect(0)
# print(fx.params(limit=40))
```

选定一个连续控制后执行。只使用 FL 返回的索引和原名。避免同时修改自动化正在驱动的控制。批量校验失败会尝试恢复已写的值，恢复失败会列出旧值。它不能撤销插件内部未公开的连带变化。

```python
p = inst.params("cutoff", limit=16)[0]
receipt = inst.patch_verified({p.index: 0.55}, expected={p.index:p.name})
print(receipt)
fl.save()
```

接着让 Codex 调用 fl-offline 的 fl_export，project 传 @agent，min_seconds 设为预期最短时长。也可在保存并关闭 FL 后单独运行以下命令。

```powershell
.\offline\.venv\Scripts\python.exe .\offline\verify_windows.py --render --min-seconds 5
```

检查 take-* 目录的 WAV 及 result.json，核对长度、音色与采样率。改另一个值重新生成，等响度试听后再决定是否保留。FL 会用当前离线导出设置，关闭拆分混音轨。只导出已保存项目，支持工作目录中的 .flp 或固定的 @agent 文件。导出时自动暂存项目内的相对音频引用。外部路径和插件音色库依赖本机设置。详见 [批量续跑与缓存](offline/EXPORT.md)。遇到缺采样或授权对话框，先在 FL 内检查。若已有 FL 窗口接管命令或无新文件，关闭 FL 后重试。自动校验能发现无输出、静音和时长不足，不能证明每个插件都已正确还原。默认超时 900 秒，长任务需相应增大 Codex 的 tool_timeout_sec。

## 在外部宿主筛选 VST3

工作目录放入 test.mid 或 input.wav，向 fl-offline 发以下工具调用。路径都是相对工作目录，插件名称按白名单。每次加载独立进程，超时 300 秒。大型音色加载也计入超时。

- plugins() 列出别名。vst3_inspect(alias="tape", query="gain") 按名称筛选，一页 64 个，可传 start。
- vst3_render(alias="tape", source="input.wav", values={"input_gain":0.45}, tail=0) 处理 WAV 或 FLAC，写浮点 WAV。把返回的 state 路径传给下一次同插件的 inspect 或 render 可恢复快照。状态文件和同名 JSON 要一起保留。
- vst3_render(alias="surge", source="test.mid", values={}, tail=2) 为乐器传入按速度图转换的 MIDI，输出 48 kHz 双声道。单实例合并所有 MIDI 轨，保留通道和 CC，暂不设置宿主速度同步，不接收 SysEx。支持最多 15 分钟的素材。
- audio_check(file="input.wav") 复核响度与真峰值估计。短于 400 ms 的片段可能无综合响度。
- 外部宿主的状态不能直接导回 FLP。比较 FL 参数名称、显示单位及归一化响应后再调用 patch_verified。若 FL 不暴露对应控制，可把离线 WAV 当作音频轨，保留 MIDI 和快照备查。此版本不自动加载任意 VST3 到 FL 通道。

## 本地测试

测试使用 Python 3.12。离线环境安装 offline/requirements.txt 和 pytest 后在 offline 内运行 python -m pytest -q tests。设置 TEST_VST3 指向真实 CHOWTapeModel.vst3 才会执行真实插件测试。实时测试在 mcp-server 内运行 uv sync --frozen 后执行 uv run python -m pytest tests/test_verified.py tests/test_manual.py tests/test_actions.py tests/test_controller_framing.py tests/test_carrier_wire.py。原仓库全量测试还需让项目根目录位于 PYTHONPATH。
