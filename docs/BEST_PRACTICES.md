# MTP 最佳实践

本文档面向人类开发者，介绍如何有效使用 MTP 构建 AI 应用。

> **注意**：本文档关注架构、集成和部署等人类关心的话题。技术细节（如 heap、instance 管理）已集成到工具文档中，AI 会在使用时自动学习。

## 目录

- [MTP 是什么](#mtp-是什么)
- [快速开始](#快速开始)
- [AI 集成指南](#ai-集成指南)
- [项目组织](#项目组织)
- [部署指南](#部署指南)
- [安全最佳实践](#安全最佳实践)
- [故障排查](#故障排查)

---

## MTP 是什么

**MTP (Model Tool Protocol)** 是下一代 AI 时代的 infra 管理工具，旨在替代 MCP。

### 核心理念

MTP 的设计理念是：**为 AI Agent 提供统一的工具调用能力**。

- **统一接口**：一个 `python_exec` 工具即可访问所有 infra
- **自动文档**：AI 通过工具文档自动学习如何使用
- **状态持久化**：跨调用保持上下文
- **多源集成**：支持 MCP、OpenAPI、Python、命令行工具

### MTP vs MCP

| 特性 | MCP | MTP |
|------|-----|-----|
| 定位 | 协议标准 | 完整的 infra 管理平台 |
| 工具类型 | 仅 MCP 服务器 | MCP + OpenAPI + Python + 命令行 |
| 管理方式 | 手动配置 | CLI + 注册表 + 自动化 |
| AI 集成 | 需要适配 | 原生支持多种 AI 框架 |

---

## 快速开始

### 安装

```bash
pip install mtp
```

### 3 分钟上手

1. **注册工具**：
```bash
# 添加 GitHub MCP 服务器
mtp add mcp github --env GITHUB_TOKEN=your_token

# 添加 OpenAPI
mtp add openapi myapi https://api.example.com/openapi.json

# 添加命令行工具
mtp add cmd curl curl
```

2. **创建 AI Agent**（只需 7 行代码）：
```python
import sys
from pydantic_ai import Agent
from mtp.adapters import PydanticAdapter

agent = Agent('openai:gpt-4', tools=[PydanticAdapter().tool()])
print(agent.run_sync(" ".join(sys.argv[1:])).data)
```

3. **运行**：
```bash
python agent.py "使用 GitHub 工具列出我的仓库"
```

就这么简单！AI 会自动发现并使用你注册的所有工具。

---

## AI 集成指南

### 选择合适的 AI 框架

MTP 支持多种 AI 框架，根据你的需求选择：

| 框架 | 适用场景 | 集成方式 |
|------|---------|---------|
| **Pydantic AI** | 新项目、需要类型安全 | `PydanticAdapter().tool()` |
| **LangChain** | 现有 LangChain 项目 | `LangchainAdapter().tools()` |
| **Claude Code** | 交互式开发、原型验证 | `mtp mcp --aggregate` |
| **OpenAI API** | 直接调用 OpenAI | `APIAdapter().app()` |

### Pydantic AI 集成（推荐）

最现代的集成方式，提供完整的类型安全：

```python
from pydantic import BaseModel
from pydantic_ai import Agent, ToolOutput
from mtp.runtime import Instance
from mtp.adapters import PydanticAdapter

# 定义输出结构
class Result(BaseModel):
    status: str
    data: dict | None = None

# 创建 Agent
instance = Instance()
agent = Agent(
    model='openai:gpt-4',
    output_type=ToolOutput(Result),
    system_prompt="Use python_exec to run code. Set result variable.",
    tools=[PydanticAdapter(instance).tool()],
)

# 运行
result = await agent.run("分析数据并生成报告")
print(result.output.data)
```

**优势**：
- 类型安全的输入输出
- 异步支持
- 流式输出
- 现代 Python 语法

### Claude Code 集成

最简单的集成方式，无需编写代码：

```bash
# 启动 MCP 服务器
mtp mcp --aggregate
```

在 Claude Code 配置中添加：
```json
{
  "mcpServers": {
    "mtp": {
      "command": "mtp",
      "args": ["mcp", "--aggregate"]
    }
  }
}
```

**使用场景**：
- 快速原型验证
- 交互式开发
- 学习和实验
- 无需编写代码即可使用所有工具

### LangChain 集成

适合现有 LangChain 项目：

```python
from langchain.agents import AgentExecutor, create_openai_functions_agent
from langchain_openai import ChatOpenAI
from mtp.adapters import LangchainAdapter

tools = LangchainAdapter().tools()
llm = ChatOpenAI(model="gpt-4")
agent = create_openai_functions_agent(llm, tools, prompt)
executor = AgentExecutor(agent=agent, tools=tools)

result = executor.invoke({"input": "你的任务"})
```

### 系统提示最佳实践

好的系统提示能显著提升 AI 的工具使用效果：

```python
system_prompt = """
You have access to python_exec tool for running Python code.

Guidelines:
1. Always set the final output to a variable named 'result'
2. Use the infra tools available in MTP (check tool documentation)
3. Handle errors gracefully in your code
4. Keep code concise and focused

Example:
result = {'status': 'success', 'data': [1, 2, 3]}
"""
```

**关键要素**：
- 明确工具使用规则
- 提供示例
- 说明输出格式
- 错误处理指导

---

## 项目组织

### 推荐的目录结构

```
my-ai-project/
├── infra.yaml              # MTP 配置文件
├── agent.py                # AI Agent 主程序
├── prompts/                # 系统提示模板
│   └── system.txt
├── tools/                  # 自定义 Python 工具（可选）
│   └── custom_tools.py
└── tests/                  # 测试
    └── test_agent.py
```

### infra.yaml 管理

**开发环境**：
```yaml
# infra.dev.yaml
infras:
  - name: github
    type: mcp
    transport: stdio
    command: npx
    args: ["@modelcontextprotocol/server-github"]
    env:
      GITHUB_TOKEN: "${GITHUB_TOKEN_DEV}"

dependency:
  - pytest
  - ipdb
```

**生产环境**：
```yaml
# infra.prod.yaml
infras:
  - name: github
    type: mcp
    transport: streamhttp
    url: https://mcp.internal.company.com/github
    headers:
      Authorization: "Bearer ${GITHUB_TOKEN_PROD}"

dependency:
  - gunicorn
```

**环境切换**：
```bash
# 开发
export MTP_INFRA=./infra.dev.yaml
python agent.py

# 生产
export MTP_INFRA=./infra.prod.yaml
python agent.py
```

---

## 部署指南

### Docker 部署

```dockerfile
FROM python:3.11-slim

WORKDIR /app

# 安装依赖
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制代码
COPY . .

# 初始化 MTP 工具
RUN mtp install --infra ./infra.yaml

EXPOSE 8000

CMD ["python", "agent.py"]
```

### API 服务部署

使用 MTP 内置的 API 服务：

```python
# api_server.py
from mtp.adapters import APIAdapter

adapter = APIAdapter()
app = adapter.app(path="/mtp")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
```

**生产部署**：
```bash
# 使用 Gunicorn + Uvicorn
gunicorn api_server:app \
  -w 4 \
  -k uvicorn.workers.UvicornWorker \
  --bind 0.0.0.0:8000
```

### 健康检查

```python
from fastapi import FastAPI
from mtp.adapters import APIAdapter

adapter = APIAdapter()
app = adapter.app(path="/mtp")

@app.get("/health")
def health_check():
    return {"status": "healthy"}
```

---

## 安全最佳实践

### 环境变量管理

**永远不要在代码中硬编码敏感信息**：

```python
# ❌ 错误
mtp add mcp github --env GITHUB_TOKEN=ghp_xxxxx

# ✅ 正确
mtp add mcp github --env GITHUB_TOKEN=${GITHUB_TOKEN}
```

**使用 .env 文件**：
```bash
# .env
GITHUB_TOKEN=ghp_xxxxx
OPENAI_API_KEY=sk-xxxxx
```

```python
# 加载环境变量
from dotenv import load_dotenv
load_dotenv()
```

### 输入验证

AI 生成的代码可能包含危险操作，建议：

1. **限制代码执行权限**
2. **使用沙箱环境**
3. **监控和日志记录**

### API 访问控制

```python
from fastapi import FastAPI, Header, HTTPException
from mtp.adapters import APIAdapter

adapter = APIAdapter()
app = adapter.app(path="/mtp")

@app.middleware("http")
async def verify_token(request, call_next):
    token = request.headers.get("Authorization")
    if not token or not verify_api_token(token):
        raise HTTPException(status_code=401)
    return await call_next(request)
```

---

## 故障排查

### 常见问题

#### 1. AI 无法找到工具

**症状**：AI 说"我没有访问该工具的权限"

**解决方案**：
```bash
# 检查工具是否注册
mtp list

# 重新生成文档
mtp doc

# 确认系统提示包含工具文档
```

#### 2. 工具调用失败

**症状**：工具返回错误或超时

**解决方案**：
```python
# 检查工具输出
from mtp.runtime import Instance

instance = Instance()
output = instance.exec("result = your_code")

if output.traceback:
    print(f"Error: {output.traceback.exc_type}")
    print(f"Message: {output.traceback.exc_value}")
```

#### 3. 环境变量未加载

**症状**：MCP 服务器报告缺少 API 密钥

**解决方案**：
```bash
# 检查环境变量
echo $GITHUB_TOKEN

# 重新加载
export GITHUB_TOKEN=your_token
mtp mcp --aggregate
```

#### 4. 性能问题

**症状**：AI 响应缓慢

**优化建议**：
- **利用渐进发现**：避免一次性加载所有工具定义，让 AI 通过 `help()` 和 `dir()` 按需探索
- **利用 Memory as Context**：将大数据存储在 Python 内存中，避免在上下文中反复传递
- 使用更快的模型（如 gpt-3.5-turbo）
- 减少系统提示长度
- 使用流式输出提升用户体验
- 考虑缓存常用结果

### 调试技巧

```python
# 启用详细日志
import logging
logging.basicConfig(level=logging.DEBUG)

# 查看工具文档
from mtp.core.docgen import help_doc
print(help_doc())

# 测试工具调用
from mtp.runtime import Instance
instance = Instance()
output = instance.exec("result = 'test'")
print(output)
```

---

## 总结

MTP 的核心价值在于**简化 AI 与工具的集成**：

1. **统一接口**：一个 `python_exec` 工具访问所有 infra
2. **自动学习**：AI 通过工具文档自动学习使用方法
3. **多框架支持**：Pydantic AI、LangChain、Claude Code 等
4. **生产就绪**：完整的部署和安全方案

**下一步**：
- 查看 [CLI 指南](./CLI_GUIDE.md) 了解命令详情
- 查看 [SDK 指南](./SDK_GUIDE.md) 了解 API 使用
- 查看 [核心设计](./CORE_DESIGN.md) 了解架构原理

**需要帮助？** 查看项目文档或提交 Issue。

