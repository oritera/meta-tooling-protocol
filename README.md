# MTP (Meta Tooling Protocol)

**Python Is All You Need.**

MTP 是下一代 AI 交互方式，让 AI 通过 Python 解决所有问题，将交互效率提升 2 倍以上。

## 核心理念

传统的 MCP/Function Call 为每个功能定义独立工具：

```
AI: 我需要读取文件
→ 调用 read_file 工具
→ 等待响应
→ 我需要分析数据
→ 调用 analyze_data 工具
→ 等待响应
→ 我需要生成报告
→ 调用 generate_report 工具
```

MTP 只提供一个 `python_exec` 工具：

```
AI: 我需要读取文件、分析数据、生成报告
→ 写 Python 代码一次性完成
→ 返回结果
```

**结果**：交互次数减少 70%，Token 消耗减半，效率提升 2 倍。

## Quick Start

### 在线安装

```bash
pip install meta-tooling-protocol
```

### 离线安装

适用于无网络环境（内网机器、CI 离线节点等）。

**1. 在有网机器上准备离线包**

```bash
# 构建 wheel
pip install build
python -m build

# 下载全部依赖到 dist/deps/
mkdir -p dist/deps
pip download -d dist/deps \
  "pydantic>=2.0.0" "httpx>=0.25.0" "pyyaml>=6.0" "rich>=13.0.0" \
  "typer>=0.9.0" "IPython>=8.0.0" "nbformat>=5.0.0" "docstring-parser>=0.15"

# 打包成一个压缩包
tar -czf mtp-offline-0.1.2.tar.gz dist/
```

**2. 拷贝到目标机器并安装**

```bash
tar -xzf mtp-offline-0.1.2.tar.gz
pip install --no-index --find-links dist/deps --find-links dist meta-tooling-protocol
```

安装完成后验证：

```bash
mtp --help
python -c "import mtp; print('OK')"
```

### 在 AI 编辑器中使用

先安装工具：

```bash
mtp add mcp playwright
```

然后按你使用的编辑器配置 MCP 服务器：

#### Claude Code

**方式一：MCP 命令（最简单）**

```bash
claude mcp add --transport stdio mtp -- mtp mcp
```

**方式二：Claude Code Plugin（推荐，功能更完整）**

Plugin 除了 MCP 服务器外，还提供 Slash Commands 和 Skills：

```bash
# 直接指定 plugin 目录启动
claude --plugin-dir ./claude-code-plugin
```

Plugin 提供的能力：

| 类型 | 名称 | 说明 |
|------|------|------|
| MCP | `python_exec` | 持久化 Python 运行时，自动通过 `uvx` 启动 |
| 命令 | `/mtp:setup` | 安装和配置 MTP 环境 |
| 命令 | `/mtp:doc` | 查看已注册工具的文档 |
| 命令 | `/mtp:tools` | 列出所有可用工具 |
| 命令 | `/mtp:add` | 添加新工具（MCP、OpenAPI、Python、CLI） |
| Skill | `mtp-usage` | 如何使用 `python_exec`、导入工具、探索 API |
| Skill | `mtp-developer` | 如何用 `@namespace`/`@toolset`/`@tool` 创建自定义工具 |

> **前置要求**：Plugin 使用 `uvx` 自动下载 MTP，需先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)：
> - Linux/macOS: `curl -LsSf https://astral.sh/uv/install.sh | sh`
> - Windows: `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`

快速体验：

```bash
claude --plugin-dir ./claude-code-plugin
# 在 Claude Code 中输入：
#   /mtp:setup        ← 初始化环境
#   /mtp:add          ← 添加工具
#   然后直接对话，AI 会通过 python_exec 调用所有工具
```

#### Cursor

在 `.cursor/mcp.json`（项目级）或 `~/.cursor/mcp.json`（全局）中添加：

```json
{
  "mcpServers": {
    "mtp": {
      "command": "uvx",
      "args": ["--from", "meta-tooling-protocol[mcp]", "mtp", "mcp"]
    }
  }
}
```

#### Windsurf

编辑 `~/.codeium/windsurf/mcp_config.json`（或点击 Cascade 面板右上角 MCPs 图标 → Configure）：

```json
{
  "mcpServers": {
    "mtp": {
      "command": "uvx",
      "args": ["--from", "meta-tooling-protocol[mcp]", "mtp", "mcp"]
    }
  }
}
```

#### OpenAI Codex CLI

通过命令行添加：

```bash
codex mcp add mtp -- uvx --from 'meta-tooling-protocol[mcp]' mtp mcp
```

或编辑 `~/.codex/config.toml`：

```toml
[mcp_servers.mtp]
command = "uvx"
args = ["--from", "meta-tooling-protocol[mcp]", "mtp", "mcp"]
```

#### OpenCode

编辑 `~/.config/opencode/opencode.json`：

```json
{
  "mcpServers": {
    "mtp": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "meta-tooling-protocol[mcp]", "mtp", "mcp"]
    }
  }
}
```

#### Cline / VS Code

在 `.vscode/mcp.json` 中添加：

```json
{
  "mcpServers": {
    "mtp": {
      "command": "uvx",
      "args": ["--from", "meta-tooling-protocol[mcp]", "mtp", "mcp"]
    }
  }
}
```

> **提示**：所有编辑器的核心命令相同，只是配置文件位置和格式不同。如果已通过 `pip install meta-tooling-protocol[mcp]` 安装，可将 `uvx --from ...` 替换为直接调用 `mtp mcp`。

配置完成后即可直接对话：
- "用 Playwright 打开百度并截图"
- "分析这个 CSV 文件并生成报告"

MTP 只暴露一个 `python_exec` 工具，AI 会自动用 Python 调用所有能力。

### 在代码中使用

7 行代码构建一个完整的 Agent：

```python
import sys
from pydantic_ai import Agent
from mtp.adapters import PydanticAdapter

agent = Agent('openai:gpt-4', tools=[PydanticAdapter().tool()])
print(agent.run_sync(" ".join(sys.argv[1:])).data)
```

运行：
```bash
python agent.py "分析数据并导出 Excel"
```

AI 会在 `python_exec` 中使用工具：

```python
# 从 mtp.tools 导入工具
from mtp.tools import playwright, github
playwright.goto(url="https://example.com")
repos = github.list_repos(owner="anthropics")
```

**工具可单独使用**：无需 MCP/CLI，直接通过 SDK 调用即可。完整 API 参考见 [SDK 使用指南](./docs/SDK_GUIDE.md)。

### 通过代码启动 MCP 服务

除了 `mtp mcp`，也可以直接在代码中启动 MCP 服务器：

```python
from mtp.adapters import MCPAdapter

# stdio 模式（适合本地集成）
MCPAdapter(aggregate=True).serve_stdio()

# HTTP 模式
# MCPAdapter(aggregate=True).serve_http(host="0.0.0.0", port=8000, path="/mcp")
```

### 工具管理

```bash
# 添加 MCP 服务器
mtp add mcp github --env GITHUB_TOKEN=$GITHUB_TOKEN

# 添加 OpenAPI
mtp add openapi myapi https://api.example.com/openapi.json

# 添加命令行工具
mtp add cmd curl curl

# 列出所有工具
mtp list
```

MTP 是 Agent 时代的包管理器，统一管理所有工具。

## 使用场景

**安全测试**
- 自动化渗透测试（腾讯云 AI 渗透赛第四名）
- 漏洞扫描和分析
- 安全报告生成

**数据分析**
- CSV/Excel 数据处理
- 数据可视化
- 自动生成报告

**API 集成**
- 调用任意 OpenAPI 服务
- GitHub/GitLab 自动化
- 云服务管理

**自定义 Agent**
- 快速构建专属 Agent
- 集成到现有应用
- 支持 Pydantic AI 等框架

## 核心特性

- **持久化执行**：基于 IPython，跨调用保持状态，内存即上下文，数据留在 Python 内存中
- **渐进发现**：极简的工具描述，通过 `help()` 和 `dir()` 逐步探索工具能力，避免上下文膨胀
- **装饰器 SDK**：简洁的 `@namespace`、`@toolset`、`@tool` 装饰器系统，快速注册自定义工具
- **多协议支持**：REST API、MCP、Function Call、Pydantic AI
- **统一管理**：通过 `infra.yaml` 管理所有工具（MCP、OpenAPI、Python、CLI）
- **MCP 兼容**：支持 Anthropic 官方 MCP Registry，可透传和聚合 MCP 服务

## 文档

| 文档 | 描述 |
|------|------|
| [Quick Start](./docs/QUICKSTART.md) | Neo4j 实战教程，演示内存持久化和连续查询 |
| [CLI 使用指南](./docs/CLI_GUIDE.md) | 命令行工具详细使用方法 |
| [SDK 使用指南](./docs/SDK_GUIDE.md) | Python SDK 完整 API 参考 |
| [最佳实践](./docs/BEST_PRACTICES.md) | AI 集成、项目组织、部署指南 |
| [核心设计](./docs/CORE_DESIGN.md) | 架构原理和设计理念 |

## License

MIT
