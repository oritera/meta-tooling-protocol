# Meta Tooling Protocol (MTP)

> **Python Is All You Need.**

`meta-tooling-protocol`（简称 **MTP**）是将 [chainreactors/tinyctfer](https://github.com/chainreactors/tinyctfer) 的 Meta-Tooling 路线推进到极致的通用开源实现：向下兼容 MCP，以持久化 Python 运行时作为统一执行面，用代码组合代替碎片化的 Function Call。

此前我们在腾讯云 AI 渗透黑客松中开源了原型 [tinyctfer](https://github.com/chainreactors/tinyctfer)（第四名），验证了把零碎工具收口进持久化 Python 运行时的威力；**MTP** 则彻底剥离业务耦合，将其重构为可独立运行、也可直接嵌入任意 Agent 框架的通用基础设施。

## 核心设计

- **Python as DSL（最小工具面）**：仅向 Agent 暴露 `python_exec`（及可选多实例原语 `new_instance` / `list_instances` / `close_instance`）。循环、分支、重试、并发与多工具编排全部交给原生 Python，一次执行完成多步任务。
- **Memory as Context（持久化运行时）**：基于持久化 IPython `Instance`、跨实例共享 `heap`（支持按 key 加锁）与异步 `Job` 子系统（`job_start(shell(...))`）。连接、大对象与中间结果常驻进程内存，不反复进出模型上下文，并支持持久化为 `.ipynb`。
- **Unified Infra & Progressive Discovery（统一基础设施与渐进发现）**：通过 `infra.yaml` 将 **MCP / OpenAPI / Python / CLI** 统一抽象为 `namespace → toolset → tool`（`from mtp.tools import <name>`）。初始上下文仅注入极简目录，Agent 按需调用 `docs()` / `dir()` / `help()` 逐层探索。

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
pip install "meta-tooling-protocol[mcp]"   # 核心运行时 + CLI + MCP Server（推荐）
pip install "meta-tooling-protocol[all]"   # 含 FastAPI + MCP
```

或使用 `uvx` 零安装启动：`uvx --from "meta-tooling-protocol[mcp]" mtp mcp`

### 2. 注册与管理工具

```bash
mtp add mcp playwright                                     # MCP Server（支持官方 Registry）
mtp add openapi petstore https://api.example.com/spec.json # OpenAPI 自动生成 SDK
mtp add python ./my_tools.py                               # 本地 Python 工具
mtp add cmd curl curl                                      # 命令行工具封装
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
      "args": ["--from", "meta-tooling-protocol[mcp]", "mtp", "mcp"]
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

## 文档

- [架构设计](./docs/DESIGN.md) — Memory as Context、渐进发现与分层架构
- [示例代码](./examples/README.md) · [Claude Code Plugin](./claude-code-plugin/README.md)

## Reference

- [chainreactors/tinyctfer](https://github.com/chainreactors/tinyctfer) — MTP 早期原型与 Meta-Tooling 实战实现
- [腾讯云 AI 渗透黑客松](https://zc.tencent.com/competition/competitionHackathon?code=cha004) · [技术文章（公众号）](https://mp.weixin.qq.com/s/jT4poWZ4Gfu3faXvul07HA) · [Bilibili 分享视频](https://www.bilibili.com/video/BV1z12eBkETz) · [Slides: Intent Is All You Need](https://wiki.chainreactors.red/blog/2025/12/01/intent_is_all_you_need/)
- [Anthropic — Code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp)
- [Cloudflare — Code Mode: the better way to use MCP](https://blog.cloudflare.com/code-mode/)
- [CodeAct — Executable Code Actions Elicit Better LLM Agents (ICML 2024)](https://arxiv.org/abs/2402.01030)
- [Model Context Protocol (MCP)](https://modelcontextprotocol.io/)

## License

[MIT](./LICENSE)
