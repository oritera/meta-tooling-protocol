# MTP Quick Start: Neo4j ATT&CK 知识图谱实战

本教程通过一个完整的实战案例，演示 MTP 的核心优势：**内存持久化 + 自然语言驱动的连续操作**。

我们将连接 Neo4j 图数据库中的 ATT&CK 知识图谱，通过多次连续的 `python_exec` 调用完成探索、统计和深度分析——全程只建立一次数据库连接。

## 前置条件

- Python 3.11+
- Neo4j 数据库实例（本例使用 `bolt://127.0.0.1:7687`）
- 已导入 ATT&CK 数据（或任意图数据）

## 第一步：安装 MTP 和 Neo4j 驱动

MTP 支持完全离线安装，适用于内网、无外网的服务器等场景。

### 1.1 在有网机器上准备离线包

```bash
# 克隆项目并构建
git clone <repo> && cd src/mtp
pip install build
python -m build

# 下载 MTP 全部依赖
mkdir -p dist/deps
pip download -d dist/deps \
  "pydantic>=2.0.0" "httpx>=0.25.0" "pyyaml>=6.0" "rich>=13.0.0" \
  "typer>=0.9.0" "IPython>=8.0.0" "nbformat>=5.0.0" "docstring-parser>=0.15"

# 下载 neo4j 驱动及其依赖
pip download -d dist/deps neo4j

# 打成一个压缩包
tar -czf mtp-offline.tar.gz dist/
```

### 1.2 拷贝到目标机器并安装

```bash
# 解压
tar -xzf mtp-offline.tar.gz

# 离线安装 MTP（--no-index 禁止访问 PyPI）
pip install --no-index --find-links dist/deps --find-links dist meta-tooling-protocol

# 离线安装 neo4j 驱动到 MTP 运行时
mtp pip install --no-index --find-links dist/deps neo4j

# 验证
mtp --help
python -c "import mtp; print('OK')"
```

`mtp pip` 会将包安装到 MTP 的运行时环境中，确保 `python_exec` 中可以直接 `import`。

## 第二步：配置 AI 编辑器

以 Claude Code 为例：

```bash
# 方式一：MCP 命令
claude mcp add --transport stdio mtp -- mtp mcp

# 方式二：Plugin（推荐）
claude --plugin-dir ./claude-code-plugin
```

配置完成后，AI 即可通过 `python_exec` 工具执行 Python 代码。

## 第三步：连续查询实战

以下展示在 AI 对话中通过多次 `python_exec` 调用完成的完整流程。**核心优势：变量和连接在内存中持久存在，无需重复初始化。**

### 3.1 建立连接（驻留内存）

```python
# python_exec 调用 1
from neo4j import GraphDatabase

driver = GraphDatabase.driver(
    "bolt://127.0.0.1:7687",
    auth=("neo4j", "your_password")
)

with driver.session() as s:
    info = s.run("CALL dbms.components() YIELD name, versions, edition").single()

f"连接成功: {info['name']} {info['versions'][0]} ({info['edition']})"
# → 连接成功: Neo4j Kernel 5.26.20 (community)
```

> `driver` 对象现在驻留在 MTP 的 IPython 运行时内存中，后续调用无需重新创建。

### 3.2 探索图结构——节点标签

```python
# python_exec 调用 2 —— driver 仍在内存中
with driver.session() as s:
    labels = s.run("CALL db.labels() YIELD label RETURN label ORDER BY label").values()

    stats = []
    for (label,) in labels:
        count = s.run(f"MATCH (n:`{label}`) RETURN count(n) AS c").single()["c"]
        stats.append((label, count))

"\n".join(f"  :{label}  →  {count} 个节点" for label, count in stats)
```

输出示例：

```
  :Analytic          →  2032 个节点
  :Campaign          →  56 个节点
  :Group             →  238 个节点
  :Mitigation        →  493 个节点
  :Software          →  996 个节点
  :Tactic            →  40 个节点
  :Technique         →  1094 个节点
  ...
  总计: 20 个标签, 6491 个节点
```

### 3.3 统计关系类型

```python
# python_exec 调用 3
with driver.session() as s:
    rels = s.run("CALL db.relationshipTypes() YIELD relationshipType AS type RETURN type").values()

    rel_stats = []
    for (rtype,) in rels:
        count = s.run(f"MATCH ()-[r:`{rtype}`]->() RETURN count(r) AS c").single()["c"]
        rel_stats.append((rtype, count))

"\n".join(f"  [{rtype}]  →  {count} 条" for rtype, count in rel_stats)
```

输出示例：

```
  [USES]        →  25974 条
  [MITIGATES]   →  4333 条
  [IN_TACTIC]   →  1395 条
  [DETECTS]     →  898 条
  ...
  总计: 17 种关系, 55834 条边
```

### 3.4 渐进发现——探索节点属性

遇到不确定的字段名时，可以直接查询 schema：

```python
# python_exec 调用 4
with driver.session() as s:
    props = s.run("MATCH (t:Technique) RETURN keys(t) AS k LIMIT 1").single()["k"]

f"Technique 属性: {props}"
# → ['attack_id', 'name', 'description', 'platforms', 'is_subtechnique', ...]
```

> 这就是 MTP 的**渐进发现**理念——先探索结构，再精确查询，所有中间结果都保持在内存中。

### 3.5 Top 10 最常被使用的 ATT&CK 技术

```python
# python_exec 调用 5 —— 用发现的 attack_id 字段
with driver.session() as s:
    top_tech = s.run("""
        MATCH (g)-[:USES]->(t:Technique)
        WHERE NOT (t)-[:SUB_ITEM_OF]->()
        WITH t, count(g) AS usage
        ORDER BY usage DESC LIMIT 10
        OPTIONAL MATCH (t)-[:IN_TACTIC]->(tac:Tactic)
        RETURN t.attack_id AS id, t.name AS technique, usage,
               collect(tac.name) AS tactics
        ORDER BY usage DESC
    """).data()

for i, row in enumerate(top_tech, 1):
    print(f"{i:2d}. {row['id']} | {row['technique']} ({row['usage']}次)")
    print(f"    战术: {', '.join(row['tactics'])}")
```

输出示例：

```
 1. T1105 | Ingress Tool Transfer (498次)
    战术: Command and Control
 2. T1082 | System Information Discovery (403次)
    战术: Discovery
 3. T1083 | File and Directory Discovery (355次)
    战术: Discovery
 ...
```

### 3.6 APT 组织技术覆盖度排名

```python
# python_exec 调用 6
with driver.session() as s:
    apt_coverage = s.run("""
        MATCH (g:Group)-[:USES]->(t:Technique)-[:IN_TACTIC]->(tac:Tactic)
        WITH g, count(DISTINCT t) AS tech_count, count(DISTINCT tac) AS tactic_count,
             collect(DISTINCT tac.name) AS tactics
        ORDER BY tech_count DESC LIMIT 10
        RETURN g.name AS name, g.attack_id AS id, tech_count, tactic_count, tactics
    """).data()

for i, row in enumerate(apt_coverage, 1):
    print(f"{i:2d}. {row['id']} | {row['name']}")
    print(f"    技术: {row['tech_count']}项 | 战术覆盖: {row['tactic_count']}个")
```

输出示例：

```
 1. G0094 | Kimsuky
    技术: 109项 | 战术覆盖: 14个
 2. G0032 | Lazarus Group
    技术: 94项 | 战术覆盖: 15个
 3. G0007 | APT28
    技术: 91项 | 战术覆盖: 14个
 ...
```

### 3.7 深入分析：Volt Typhoon 完整攻击矩阵

```python
# python_exec 调用 7
with driver.session() as s:
    vt = s.run("""
        MATCH (g:Group {name: "Volt Typhoon"})-[:USES]->(t:Technique)-[:IN_TACTIC]->(tac:Tactic)
        WITH tac, collect(DISTINCT {id: t.attack_id, name: t.name}) AS techs
        ORDER BY tac.name
        RETURN tac.name AS tactic, techs
    """).data()

for row in vt:
    print(f"\n[{row['tactic']}] ({len(row['techs'])}项)")
    for t in row["techs"]:
        print(f"  - {t['id']}: {t['name']}")
```

输出示例：

```
[Collection] (6项)
  - T1074: Data Staged
  - T1005: Data from Local System
  - T1056.001: Keylogging
  ...

[Discovery] (24项)
  - T1046: Network Service Discovery
  - T1082: System Information Discovery
  ...

[Defense Evasion] (13项)
  ...

共计 91 项技术，覆盖 12 个战术维度
```

### 3.8 关闭连接

```python
# python_exec 调用 8
driver.close()
"连接已关闭"
```

## 为什么用 MTP？

上述 8 次连续调用完美展示了 MTP 相比传统 MCP 的核心差异：

| 对比项 | 传统 MCP | MTP |
|--------|----------|-----|
| 每次调用 | 独立进程，状态不保持 | 持久化运行时，变量驻留内存 |
| 数据库连接 | 每次重新建连、认证 | 建立一次，后续复用 |
| 中间数据 | 需要序列化传递或重新查询 | 直接在内存中访问 |
| 工具数量 | 每个操作一个工具定义 | 只有一个 `python_exec` |
| 探索流程 | 需要预定义所有接口 | 渐进发现：`help()` / `dir()` / 查 schema |
| Token 消耗 | 每次调用都传输工具定义 | 一个工具，按需写代码 |

**核心优势总结**：

1. **内存持久化**——`driver`、查询结果、中间变量全部驻留内存，跨调用共享
2. **渐进发现**——不确定字段名？查一下 `keys(t)` 就行，无需预定义 schema
3. **单工具万能**——不需要为 neo4j 写专门的 MCP server，`mtp pip install` 后直接用
4. **交互次数最小化**——复杂查询一次 `python_exec` 搞定，不用多轮 tool call 拼接

## 下一步

- [CLI 使用指南](./CLI_GUIDE.md)——完整的命令行工具文档
- [SDK 使用指南](./SDK_GUIDE.md)——Python SDK API 参考
- [最佳实践](./BEST_PRACTICES.md)——AI 集成、项目组织、部署指南
