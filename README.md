# Meta Tooling Protocol (MTP)

> **Python Is All You Need.**

`meta-tooling-protocol`（简称 **MTP**）是我们于 **2026 年 4 月在 TCH2 中使用并探索的开源项目**，是将早期原型 [chainreactors/tinyctfer](https://github.com/chainreactors/tinyctfer)（首届腾讯云 AI 渗透黑客松第四名）的 **Meta-Tooling** 路线推向极致的通用实现。

一句话描述 **Meta-Tooling**：**用持久化的 Python 运行时收口一切工具，用代码组合代替碎片化的 Function Call 与 MCP 交互。** MTP 向下兼容 MCP，对外默认仅暴露一个 `python_exec` 工具，即可独立运行或嵌入任意 Agent 框架。

## 核心设计

- **控制流与数据流分离（Python as DSL）**：Bash、SQL 各有适用边界，而 Python 的胶水能力与 LLM 原生编码习惯使其成为最通用的执行面。循环、分支、重试、并发与跨工具编排全部留在原生 Python 代码中，一次 `python_exec` 完成多步任务，大幅减少交互轮次与 Token 消耗。
- **Memory as Context（让计算靠近数据）**：在 *File System as Context* 之上更进一步，告别工具调用的“无状态诅咒”。基于持久化 IPython `Instance`、跨实例共享 `heap`（支持按 key 加锁）与异步 `Job` 子系统（`job_start(shell(...))`），大对象、连接与中间状态常驻进程内存——**不要把数据塞进 Context Window，而是通过变量引用把计算移到数据旁**，仅将精简结果返回给模型，并支持导出为 `.ipynb` 复现轨迹。
- **渐进发现（Progressive Discovery）**：避免启动时一次性注入大量工具定义导致上下文膨胀。初始仅提供极简工具目录，Agent 利用熟悉的 Python 语义按需调用 `docs()`、`dir()`、`help()` 逐层探索。
- **统一基础设施管理（Agentic API / CLI / MCP）**：通过 `infra.yaml` 与 `mtp` CLI 将 **MCP（支持官方 Registry、透传与聚合）**、**OpenAPI（自动生成 SDK）**、**Python 模块**与 **CLI 工具**统一抽象为 `namespace → toolset → tool`（`from mtp.tools import <name>`），像包管理器一样开箱即用。

```python
# 一次 python_exec：跨工具编排 + 内存过滤 + 控制流
from mtp.tools import github, playwright

repos = github.list_repos(owner="chainreactors")
for repo in [r for r in repos if not r["archived"]][:3]:
    playwright.goto(url=repo["html_url"])
```

```
Adapters   MCP (stdio / http) · FastAPI · Pydantic AI · CLI
   │
Core       @namespace/@toolset/@tool · docgen · loader · SessionManager
   │
Infra      MCP Proxy · OpenAPI SDK · Python Tools · Dynamic Tools · CLI
   │
Runtime    Instance (IPython) · Shared Heap · Async Job · Notebook (.ipynb)
```

## 快速开始

### 1. 安装（Python 3.11+）

```bash
pip install "meta-tooling-protocol[mcp] @ git+https://github.com/oritera/meta-tooling-protocol.git"   # 核心运行时 + CLI + MCP Server（推荐）
pip install "meta-tooling-protocol[all] @ git+https://github.com/oritera/meta-tooling-protocol.git"   # 含 FastAPI + MCP
```

或使用 `uvx` 零安装启动：`uvx --from "meta-tooling-protocol[mcp] @ git+https://github.com/oritera/meta-tooling-protocol.git" mtp mcp`

### 2. 注册与管理工具

```bash
mtp add mcp playwright                                     # MCP Server（支持官方 Registry）
mtp add openapi petstore https://api.example.com/spec.json # OpenAPI 自动生成 SDK（Agentic API）
mtp add python ./my_tools.py                               # 本地 Python 工具
mtp add cmd curl curl                                      # 命令行工具封装（Agentic CLI）
mtp pip install neo4j pandas                               # 向运行时环境安装依赖
mtp list && mtp doc                                        # 查看已注册工具与文档
```

### 3. 接入 AI 客户端

**Claude Code**：

```bash
claude mcp add --transport stdio mtp -- mtp mcp
# 或加载内置 Plugin（含 Slash Commands 与 Skills）
claude --plugin-dir ./claude-code-plugin
```

**Cursor / Windsurf / Codex / OpenCode / Cline**（MCP stdio 配置）：

```json
{
  "mcpServers": {
    "mtp": {
      "command": "uvx",
      "args": ["--from", "meta-tooling-protocol[mcp] @ git+https://github.com/oritera/meta-tooling-protocol.git", "mtp", "mcp"]
    }
  }
}
```

远程 HTTP 服务：`mtp mcp --transport http --host 0.0.0.0 --port 8000 --path /mcp`

### 4. 在代码中嵌入

```python
# 6 行构建 Agent（Pydantic AI）
import sys
from pydantic_ai import Agent, FunctionToolset
from mtp.adapters import PydanticAdapter

agent = Agent("openai:gpt-5.2", toolsets=[FunctionToolset(tools=[PydanticAdapter().tool()])])
print(agent.run_sync(" ".join(sys.argv[1:])).output)
```

自定义工具使用 `@namespace` / `@toolset` / `@tool` 声明后即可通过 `MCPAdapter(aggregate=True).serve_stdio()` 暴露，详见 [examples/](./examples/README.md)。

## 项目现状与局限

MTP 是我们在 2026 年 4 月 TCH2 实战中持续打磨的探索性项目，目前仍有一些待演进的边界：

- **模型的无状态惯性**：现有 LLM 在训练中形成了面向无状态命令行的“肌肉记忆”，有时会忽略持久化内存而重复打印大量数据，需要配合 Prompt 引导与后续调优逐步释放。
- **OpenAPI SDK 生成器与公共 Registry**：复杂 OpenAPI 规范的自动 SDK 化以及开箱即用的公共工具 Registry 仍在探索完善中。

## 文档

- [架构设计](./docs/DESIGN.md) — Memory as Context、渐进发现与分层架构
- [示例代码](./examples/README.md) · [Claude Code Plugin](./claude-code-plugin/README.md)

## Reference

- [chainreactors/tinyctfer](https://github.com/chainreactors/tinyctfer) — MTP 早期原型与 Meta-Tooling 实战实现
- [自动化渗透 Agent 的工程设计与实践](https://mp.weixin.qq.com/s/a-W6J_0q81gPRHRwHEyfKw) · [腾讯云 AI 渗透黑客松复盘](https://mp.weixin.qq.com/s/jT4poWZ4Gfu3faXvul07HA) · [Bilibili 分享视频](https://www.bilibili.com/video/BV1z12eBkETz) · [Slides: Intent Is All You Need](https://wiki.chainreactors.red/blog/2025/12/01/intent_is_all_you_need/)
- [Anthropic — Code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp)
- [Vercel — Testing if Bash is all you need](https://vercel.com/blog/testing-if-bash-is-all-you-need)
- [Cloudflare — Code Mode: the better way to use MCP](https://blog.cloudflare.com/code-mode/)
- [CodeAct — Executable Code Actions Elicit Better LLM Agents (ICML 2024)](https://arxiv.org/abs/2402.01030)
- [Model Context Protocol (MCP)](https://modelcontextprotocol.io/)

## License

[GNU AGPLv3](./LICENSE)
