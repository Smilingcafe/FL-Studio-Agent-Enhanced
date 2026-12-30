# FL Studio Agent Enhanced

面向 Windows 和 FL Studio 2026 的社区增强版。仓库提供两个独立的 MCP 服务，分别用于操作已连接的 FL Studio 和处理已保存的工程、插件及音频。

| 服务 | 适用场景 |
| --- | --- |
| `fl-live-enhanced` | 使用 `run`、`installed_vst3` 和 `live_action` 查询或操作测试工程 |
| `fl-offline` | 在独立目录导出 FLP、批量续跑、分析响度、验证插件预设和试听音色 |

先阅读 [Windows 安装与使用](START-HERE.md) 和 [离线导出与验证](offline/EXPORT.md)。首次安装前请备份 FL 设置。用独立工程完成连接测试后再操作正式工程。

## 本版改动

- 导出前核对 FLP 的事件边界、混音器数量和效果槽编号。项目内可识别的相对音频引用会随工程进入临时目录。
- 批量续跑会核对工程、受支持的采样、渲染文件和试听文件。设置 `preview=false` 可以只做渲染与测量。
- 以分块方式测量响度和真峰值，并保持块间滤波连续。导出失败后清理本次暂存的工程副本。
- 保留 Windows 受限内核和固定操作接口。请只在可信的项目中使用受信任且已获授权的插件。

测试范围、实机结果及限制见 [Windows 验证记录](WINDOWS-VALIDATION.md)。

## 来源与授权

基于 [Origami Research FL Studio Agent](https://github.com/origami-research/fl-studio-agent) 的 `1011be8` 和 Windows 增强快照 `b7a7b57`。这是独立维护的源码快照。原版命令、发布渠道和说明见 [上游 README](UPSTREAM.md)。

保留 [MIT 许可](LICENSE)、[第三方声明](NOTICE.md) 及 [FL-MCP 代码许可](offline/FL-MCP-LICENSE)。仓库中的 FLP 仅包含上游已有的空白会话模板及测试夹具。用户作品、第三方插件、FL Studio 本体、SDK 和个人设置均不随仓库提供。
