# MTP CLI 使用指南

本文档详细介绍 MTP 命令行工具的使用方法。

## 目录

- [安装与配置](#安装与配置)
- [命令概览](#命令概览)
- [添加工具 (add)](#添加工具-add)
- [列出工具 (list)](#列出工具-list)
- [删除工具 (remove)](#删除工具-remove)
- [安装依赖 (install)](#安装依赖-install)
- [包管理 (pip)](#包管理-pip)
- [文档生成 (doc)](#文档生成-doc)
- [启动 API 服务 (api)](#启动-api-服务-api)
- [启动 MCP 服务 (mcp)](#启动-mcp-服务-mcp)
- [配置文件](#配置文件)

---

## 安装与配置

### 安装 MTP CLI

```bash
pip install mtp
```

### 验证安装

```bash
mtp --help
```

### 默认路径

| 路径 | 描述 |
|------|------|
| `~/.mtp/` | MTP 根目录 |
| `./infra.yaml` | CLI 默认注册表配置文件（`-g/--global` 使用 `~/.mtp/infra.yaml`） |
| `./sdks/` | 生成的 SDK 目录（随 infra.yaml 所在目录） |
| `~/.mtp/.venv/` | MTP 虚拟环境 |

---

## 命令概览

```bash
mtp --help

Usage: mtp [OPTIONS] COMMAND [ARGS]...

Commands:
  add       添加工具（mcp/openapi/python/cmd）
  list      列出所有注册的工具
  remove    从注册表删除工具
  install   初始化 infra.yaml 或从 registry 下载
  pip       在 MTP 虚拟环境中运行 pip
  doc       生成工具文档
  api       启动 FastAPI 服务
  mcp       启动 MCP 服务器
```

---

## 添加工具 (add)

`mtp add` 使用子命令区分工具类型。

### 添加 MCP 服务器

```bash
# 从 MCP 注册表搜索并添加
mtp add mcp github

# 自定义别名
mtp add mcp github --name gh

# 指定传输方式
mtp add mcp github --transport stdio        # stdio 传输（默认）
mtp add mcp github --transport streamhttp   # HTTP 传输

# 指定服务器和版本
mtp add mcp github --server org/github-mcp --version 1.0.0

# 设置环境变量
mtp add mcp github --env GITHUB_TOKEN=your_token
mtp add mcp github --env API_KEY=key1 --env SECRET=key2

# 设置 HTTP 头（用于 streamhttp 传输）
mtp add mcp myapi --transport streamhttp --header "Authorization=Bearer token"

# 完整示例
mtp add mcp github \
  --name gh \
  --transport stdio \
  --server modelcontextprotocol/github \
  --version latest \
  --env GITHUB_TOKEN=your_token
```

### 添加 OpenAPI SDK

```bash
# 使用 openapi-python-client 生成 SDK（需提前安装）
# pip install openapi-python-client

# 从 URL 添加 OpenAPI 规范
mtp add openapi myapi https://api.example.com/openapi.json

# 从本地文件添加
mtp add openapi myapi ./spec.yaml

# 指定类型
mtp add openapi myapi ./spec.yaml --type openapi

# 自定义 openapi-python-client 配置
mtp add openapi myapi ./spec.yaml --client-config ./openapi-python-client.yml

# 添加 gRPC 服务（当前不支持 SDK 生成，仅注册信息）
mtp add openapi myservice ./service.proto --type grpc
```

### 添加 Python 模块

```bash
# 添加 Python 文件
mtp add python mytools ./tools/mytools.py

# 指定模块名
mtp add python mytools ./tools/mytools.py --module my_tools
```

### 添加命令行工具

```bash
# 简单命令
mtp add cmd curl curl

# 带参数的命令
mtp add cmd mycmd "python script.py" --arg "--verbose"
mtp add cmd mycmd "node" --arg "app.js" --arg "--port=3000"

# 指定工作目录
mtp add cmd mycmd "make" --cwd /path/to/project

# 使用 shell 模式
mtp add cmd mycmd "ls | grep test" --shell

# 设置环境变量
mtp add cmd mycmd "python" --env PYTHONPATH=/custom/path
```

### add 子命令参数摘要

| 子命令 | 说明 |
|------|------|
| `add mcp` | 从 MCP registry 添加 |
| `add openapi` | 注册 OpenAPI/gRPC SDK |
| `add python` | 注册 Python 文件或包 |
| `add cmd` | 注册命令行工具 |

常用参数：

| 参数 | 描述 | 适用子命令 |
|------|------|----------|
| `--name` | 自定义名称 | mcp |
| `source` | OpenAPI/gRPC 规范 URL 或路径（第二个位置参数，或 `--source`） | openapi |
| `path` | Python 文件或包路径（第二个位置参数，或 `--path`） | python |
| `command` | 命令行工具命令（第二个位置参数，或 `--cmd`） | cmd |
| `--type` | 类型 (openapi/grpc) | openapi |
| `--client-config` | openapi-python-client 配置路径 | openapi |
| `--transport` | 传输方式 (stdio/streamhttp) | mcp |
| `--server` | MCP 服务器名称 | mcp |
| `--version` | MCP 服务器版本 | mcp |
| `--env` | 环境变量 (可多次使用) | mcp, cmd |
| `--header` | HTTP 头 (可多次使用) | mcp |
| `--command` | MCP stdio 命令覆盖 | mcp |
| `--arg` | 命令参数 (可多次使用) | mcp, cmd |
| `--cwd` | 工作目录 | cmd |
| `--shell` | 使用 shell 执行 | cmd |
| `--module` | Python 模块名 | python |
| `--infra` | infra.yaml 路径 | 全部 |

---

## 列出工具 (list)

```bash
# 列出所有注册的工具
mtp list

# 使用自定义配置文件
mtp list --infra ./infra.yaml
```

**输出示例：**

```
SDKs:
  - myapi (openapi): https://api.example.com/openapi.json

MCP Servers:
  - github (stdio): npx @modelcontextprotocol/server-github

Python Modules:
  - mytools: ./tools/mytools.py

Commands:
  - curl: curl -s
```

---

## 删除工具 (remove)

```bash
# 删除工具
mtp remove myapi
mtp remove github

# 保留缓存的源文件
mtp remove myapi --keep-sources

# 使用自定义配置文件
mtp remove myapi --infra ./infra.yaml
```

---

## 安装依赖 (install)

`mtp install` 从 `infra.yaml` 初始化所有工具；`mtp install <name>` 则从注册中心下载并写入当前目录的 `infra.yaml`（优先 MTP registry，fallback MCP registry）。

```bash
# 从默认 infra.yaml 安装
mtp install

# 使用自定义配置文件
mtp install --infra ./infra.yaml

# 从注册中心下载
mtp install playwright

# 跳过特定步骤
mtp install --skip-openapi      # 跳过 SDK 生成
mtp install --skip-mcp          # 跳过 MCP 预取
mtp install --skip-deps         # 跳过依赖安装

# 组合跳过
mtp install --skip-openapi --skip-mcp
```

**初始化流程（无 name 时）：**

1. 读取 `infra.yaml` 配置
2. 安装 `dependency` 中列出的 pip 包
3. 生成 OpenAPI SDK
4. 预取 MCP 服务器工具信息
5. 加载 Python 模块

---

## 包管理 (pip)

`mtp pip` 在 MTP 虚拟环境中运行 pip 命令。

```bash
# 安装包
mtp pip install requests
mtp pip install pandas numpy

# 从 requirements.txt 安装
mtp pip install -r requirements.txt

# 列出已安装的包
mtp pip list

# 卸载包
mtp pip uninstall requests

# 使用本地虚拟环境（而非全局 MTP 环境）
mtp pip install pandas --venv-local
```

---

## 文档生成 (doc)

`mtp doc` 生成工具文档。

```bash
# 生成所有文档
mtp doc

# 按层级过滤
mtp doc myapi
mtp doc myapi users
mtp doc myapi users create
mtp doc myapi.users.create

# 全局搜索（不指定 namespace）
mtp doc --toolset users
mtp doc --tool create
mtp doc --toolset users --tool create

# 输出到文件
mtp doc --output docs.md

# 使用自定义配置
mtp doc myapi --infra ./infra.yaml
```

**输出格式：**

```markdown
# myapi

## users

### create

创建新用户

**签名:** `create(name: str, email: str) -> User`

**参数:**
- name: 用户名
- email: 邮箱地址

**返回:** User 对象
```

---

## 启动 API 服务 (api)

`mtp api` 启动 FastAPI REST 服务。

```bash
# 使用默认配置启动
mtp api

# 自定义主机和端口
mtp api --host 0.0.0.0 --port 8000

# 自定义路径
mtp api --path /api

# 完整示例
mtp api --host 0.0.0.0 --port 8080 --path /mtp/v1
```

**API 端点：**

| 端点 | 方法 | 描述 |
|------|------|------|
| `{path}/instances` | POST | 创建显式运行时实例 |
| `{path}/instances` | GET | 列出当前进程内所有 instance_id |
| `{path}/instances/{instance_id}` | DELETE | 关闭运行时实例 |
| `{path}/python_exec` | POST | 执行 Python 代码 |

**请求示例：**

```bash
curl -X POST http://localhost:8000/mtp/instances

curl -X POST http://localhost:8000/mtp/python_exec \
  -H "Content-Type: application/json" \
  -d '{
    "code": "1 + 1",
    "timeout": 30,
    "instance_id": "inst_123"
  }'
```

**响应示例：**

```json
{
  "stdout": "",
  "stderr": "",
  "result": 2,
  "traceback": null
}
```

---

## 启动 MCP 服务 (mcp)

`mtp mcp` 启动 MCP 服务器。

### stdio 模式

```bash
# 默认 stdio 模式
mtp mcp

# 聚合所有注册的工具
mtp mcp --aggregate
```

### HTTP 模式

```bash
# HTTP 传输
mtp mcp --transport http

# 自定义地址
mtp mcp --transport http --host 0.0.0.0 --port 8000

# 自定义路径
mtp mcp --transport http --path /mcp
```

### 过滤工具

```bash
# 只暴露特定命名空间
mtp mcp --aggregate --namespace myapi

# 只暴露特定工具集
mtp mcp --aggregate --namespace myapi --toolset users

# 只暴露特定工具
mtp mcp --aggregate --namespace myapi --toolset users --tool create
```

### mcp 命令参数

| 参数 | 描述 | 默认值 |
|------|------|--------|
| `--transport` | 传输方式 (stdio/http) | stdio |
| `--aggregate` | 聚合所有 @tool 函数 | False |
| `--namespace` | 过滤命名空间 | None |
| `--toolset` | 过滤工具集 | None |
| `--tool` | 过滤工具 | None |
| `--host` | HTTP 主机地址 | 127.0.0.1 |
| `--port` | HTTP 端口 | 8000 |
| `--path` | HTTP 路径 | /mcp |
| `--infra` | infra.yaml 路径 | ./infra.yaml（`-g` 使用 ~/.mtp/infra.yaml） |

---

## 配置文件

### infra.yaml 结构

```yaml
# 全局配置
config:
  default_generator: openapi    # 默认 SDK 生成器（openapi-python-client）

# pip 依赖
dependency:
  - requests
  - pandas
  - numpy

# Infra registry
infras:
  - name: myapi
    type: openapi
    source: https://api.example.com/openapi.json
    generator: openapi

  - name: grpc_service
    type: grpc
    source: ./protos/service.proto  # gRPC 仅注册，当前不生成 SDK

  - name: github
    type: mcp
    transport: stdio
    command: npx
    args:
      - "@modelcontextprotocol/server-github"
    server: modelcontextprotocol/github
    version: latest
    description: GitHub MCP Server

  - name: mytools
    type: python
    path: ./tools
    description: Local python tools

  - name: scanner
    type: cmd
    tools:
      - name: gogo
        command: ./gogo.exe
        description: Fast port scanner

  - name: custom_api
    type: mcp
    transport: streamable-http
    url: https://mcp.example.com/api
    headers:
      Authorization: "Bearer ${API_TOKEN}"
```

### Cmd 工具调用方式

cmd infra 会注册为命名空间（namespace），并自动创建同名 toolset：

```python
from mtp.tools import scanner

# 单工具同名时可直接调用
scanner(args=["--version"])

# 多工具时使用 scanner.<tool_name>
scanner.gogo(args=["--version"])
```

### 环境变量

配置文件支持环境变量替换：

```yaml
infras:
  - name: github
    type: mcp
    env:
      GITHUB_TOKEN: "${GITHUB_TOKEN}"     # 从环境变量读取
      API_KEY: "${API_KEY:-default}"      # 带默认值
```

### 多配置文件

```bash
# 开发环境
mtp install --infra ./infra.dev.yaml
mtp list --infra ./infra.dev.yaml

# 生产环境
mtp install --infra ./infra.prod.yaml
```

---

## 常用工作流

### 初始化新项目

```bash
# 1. 添加所需工具
mtp add mcp github --env GITHUB_TOKEN=$GITHUB_TOKEN
mtp add openapi myapi ./openapi.yaml
mtp add python helpers ./tools/helpers.py

# 2. 添加依赖
mtp pip install requests pandas

# 3. 生成文档
mtp doc --output TOOLS.md

# 4. 启动服务
mtp mcp --aggregate
```

### 从配置文件恢复

```bash
# 1. 克隆项目
git clone https://github.com/user/project.git
cd project

# 2. 初始化 MTP 环境
mtp install --infra ./infra.yaml

# 3. 验证
mtp list
```

### 开发调试

```bash
# 启动 API 服务进行调试
mtp api --host 0.0.0.0 --port 8000

# 在另一个终端测试
curl -X POST http://localhost:8000/mtp/instances

curl -X POST http://localhost:8000/mtp/python_exec \
  -H "Content-Type: application/json" \
  -d '{"code": "from mtp.runtime import heap_keys\nheap_keys()", "instance_id": "inst_123"}'
```
