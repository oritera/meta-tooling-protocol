# MTP 设计文档

MTP (Minimal Tool Protocol) 是代替并向下兼容 MCP 的 AI 基础设施解决方案。通过提供 Python 作为胶水语言 DSL，统一暴露所有基础设施。**Python is all you need.**

## 核心理念

### Memory as Context

MTP 的核心设计理念是 **Memory as Context**（内存即上下文）。

**传统 Agent 的困境**

传统的 MCP、Bash、SQL 等工具调用都是无状态的，每次调用都是独立的：

```python
# 传统方式：数据在上下文中反复传递
step1 = read_csv("1GB_data.csv")      # 返回 1GB 数据到上下文
step2 = analyze(step1)                 # 再次传递 1GB 数据
step3 = generate_report(step2)         # 继续传递数据
```

问题：
- **Token 消耗巨大**：数据在上下文中反复传递
- **上下文限制**：无法处理超过模型上下文长度的数据
- **交互次数增加**：每一步都需要一轮对话

**MTP 的解决方案**

MTP 维护一个持久化的 Python 运行时，变量在多次调用之间保持：

```python
# MTP 方式：数据留在内存中
exec("data = read_csv('1GB_data.csv')")    # 数据存储在 Python runtime
exec("analyze(data)")              # 直接使用内存中的 data
exec("generate_report(data)")               # 继续使用内存中的变量
```

**效果**：
- 上下文长度从模型的 128K 扩展到系统内存（8G/32G/1T）
- 数据留在 Python 内存中，不进入 agent 的上下文
- Token 消耗减少 50%+

### 渐进发现机制

传统的 MCP/Function Call 模式存在**上下文膨胀**问题：所有工具的完整定义在每次对话开始时全部加载到上下文中。当工具数量达到 50+ 时，可能消耗 100K+ tokens。

MTP 采用**渐进发现（Progressive Discovery）**机制：

**1. 简洁描述**

初始上下文只包含工具列表和极简描述（~500 tokens）：

```python
"""
Available tools in MTP:
- mtp.tools.github (MCP) - GitHub API integration
- mtp.tools.playwright (MCP) - Browser automation
- mtp.tools.petstore (OpenAPI) - Security platform API
- mtp.tools.gogo (Command) - Port scanner

Use help() and dir() to explore tools.
"""
```

**2. 按需获取详细文档**

AI 通过 Python 内置机制按需获取详细文档：

```python
# 探索工具功能
from mtp.tools import github
print(dir(github))  # 列出所有可用方法

# 获取详细文档
help(github.list_repos)  # 查看参数、返回值、使用示例
```

**效果对比**

| 指标 | 传统 MCP | MTP 渐进发现 |
|------|----------|--------------|
| 初始上下文 | 100K+ tokens | ~500 tokens |
| 工具调用次数 | 1 次 | 2-3 次 |
| 总 token 消耗 | ~120K | ~5K |
| 效率提升 | - | **95% token 节省** |

---

## 架构设计

### 分层架构

```
┌─────────────────────────────────────────────────────┐
│                    CLI Layer                         │
│              (mtp/cli/)                              │
├─────────────────────────────────────────────────────┤
│                 Adapter Layer                        │
│  (APIAdapter, MCPAdapter, PydanticAdapter, etc.)    │
├─────────────────────────────────────────────────────┤
│           Core Layer (mtp/core/)                     │
│  ┌─────────────┐  ┌──────────┐  ┌──────────────┐   │
│  │ decorators   │  │ docgen   │  │ openapi_doc  │   │
│  │ @tool @ns    │  │ docs()   │  │ spec parser  │   │
│  └──────┬───────┘  └────┬─────┘  └──────┬───────┘   │
│         └───────────────┼───────────────┘            │
│                         ↓                            │
├─────────────────────────────────────────────────────┤
│        Infrastructure Layer (mtp/infra/)             │
│  ┌──────────┐  ┌────────┐  ┌───────────────────┐   │
│  │ Registry │  │ models │  │ cmd/python/mcp/   │   │
│  │ 工具层级  │  │ 配置模型│  │ dynamic loaders   │   │
│  └──────────┘  └────────┘  └───────────────────┘   │
├─────────────────────────────────────────────────────┤
│           Runtime Layer (mtp/runtime/)               │
│  Instance · heap · exec · notebook                   │
└─────────────────────────────────────────────────────┘
```

### 设计原则

1. **MCP 兼容**: 完全向下兼容 MCP 协议，可无缝替代 MCP
2. **统一抽象**: 通过 `InfraManager` 统一管理多种工具类型
3. **Python DSL**: 使用 Python 作为胶水语言连接所有基础设施
4. **可扩展性**: 装饰器系统和适配器模式便于扩展
5. **持久化执行**: 基于 IPython 的持久化执行环境
6. **并发安全**: 使用 ContextVar 和锁机制保证线程安全

---

## 核心组件

### Instance - 持久化执行环境

`Instance` 是 MTP 的核心类，提供持久化的 Python 执行环境：

- 维护共享堆存储（heap）用于跨调用的数据共享
- 基于 IPython 提供交互式执行能力
- 支持 Jupyter notebook 持久化
- 提供锁机制保证并发安全

**执行流程**：

```
用户代码 → BlockingInput → Instance.exec() → IPython Shell
                                    ↓
                            BlockingOutput ← 捕获输出
                                    ↓
                            (可选) Notebook 持久化
```

### InfraManager - 基础设施管理器

`InfraManager` 负责解析 `infra.yaml`，并统一管理所有工具类型：

- **OpenAPI/gRPC**: 自动生成 SDK 并注册
- **MCP Servers**: 连接并代理 MCP 工具
- **Python Modules**: 动态加载 Python 工具
- **Command Tools**: 封装命令行工具

**三层结构约定**

所有工具最终以三层结构呈现：`namespace -> toolset -> tool`

- OpenAPI: namespace = SDK 包名，toolset = API group
- Python: namespace = 模块命名空间，toolset 由代码控制
- MCP: namespace = server name，toolset 默认同名
- Cmd: namespace = infra name，toolset 默认同名

### DocGenerator - 文档生成系统

文档生成系统支持渐进发现机制：

- **简洁描述**: 工具列表和极简描述
- **详细文档**: 通过 `help()` 和 `dir()` 按需获取
- **装饰器注册**: 使用 `@namespace`, `@toolset`, `@tool` 声明式注册

### 适配器层

MTP 使用适配器模式将核心功能暴露为多种协议：

- **APIAdapter**: 将 MTP 适配为 FastAPI REST API
- **MCPAdapter**: 将 MTP 适配为 MCP 协议（stdio/HTTP）
- **PydanticAdapter**: 转换为 Pydantic 模型

---

## 工具发现流程

```
infra.yaml ──→ InfraManager ──→ load_all() ──→ Registry
                    │                              │
            ┌───────┼────────┐              Namespace
            │       │        │                  │
         Python   MCP    OpenAPI          ┌─────┴─────┐
            │       │        │          Toolset    Tool(ns-level)
         @tool   register  register       │
            │    _mcp()   _sdk()       Tool(ts-level)
            ↓       ↓        ↓
            └───────→ Registry ←─────────┘
                         │
                    Instance.use()
                         │
                    builtins dict
```

---

## 数据模型

### BlockingInput - 工具输入

```python
class BlockingInput(BaseModel):
    code: str                           # 要执行的 Python 代码
    timeout: int = 30                   # 执行超时时间(秒)
    notebook_path: Optional[str]        # .ipynb 持久化路径
    instance_id: Optional[str]          # 运行时实例 ID
```

### BlockingOutput - 工具输出

```python
class BlockingOutput(BaseModel):
    stdout: str = ""                    # 捕获的标准输出
    stderr: str = ""                    # 捕获的标准错误
    result: Optional[Any]               # 最后表达式的值
    traceback: Optional[Traceback]      # 错误追踪信息
```

---

## 设计模式

| 模式 | 应用 | 说明 |
|------|------|------|
| 适配器模式 | APIAdapter, MCPAdapter | 将核心功能适配为不同协议 |
| 注册表模式 | InfraManager, Registry | 统一管理工具注册和发现 |
| 装饰器模式 | @namespace, @toolset, @tool | 声明式工具注册 |
| 上下文变量 | ContextVar | 管理当前实例，支持并发 |
| 策略模式 | DocGenerator | 支持多种文档生成策略 |
| 工厂模式 | ensure_instance, new_instance | 实例创建和管理 |

---

## 注册表路径

| 路径 | 描述 |
|------|------|
| `~/.mtp/` | MTP 根目录 |
| `~/.mtp/infra.yaml` | 默认注册表配置 |
| `~/.mtp/sdks/` | 生成的 SDK 目录 |
| `~/.mtp/infra/sources/` | SDK 源文件缓存 |
| `~/.mtp/.venv/` | MTP 虚拟环境 |
