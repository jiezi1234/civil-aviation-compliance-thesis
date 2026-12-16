# 02　Ubuntu 服务器开发环境搭建与验收

2026 年 12 月 15 日，已在 Ubuntu 24.04 服务器的 `/home/ubuntu/毕设` 配好 Linux 开发环境。本文接续[迁移后的开发与验收顺序](./01-服务器迁移后的开发与验收顺序.md)，记录实际配置与复测方法。[Windows 环境记录](../../开题报告/04-流程接口与环境/开发环境配置记录.md)仍适用于本机。

## 1　登录后的日常用法

用已有的 SSH 配置登录服务器，进入项目并激活环境。下列命令在服务器执行。

```bash
cd /home/ubuntu/毕设
source .venv/bin/activate
python -V
uv --version
bash scripts/server/graph.sh status
bash scripts/server/check.sh
```

Neo4j 已在运行。手动停止过服务时，使用 `bash scripts/server/graph.sh start` 等待容器就绪，再运行自检。只在需要暂停毕设图数据库时使用 `bash scripts/server/graph.sh stop`。这组命令限定了 Compose 项目名和服务名。

检索原文可以直接运行[检索脚本](../../../scripts/caac_search.py)，无需启动数据库服务或请求在线模型。

```bash
python scripts/caac_search.py "外来物" --title "运输机场外来物防范管理办法" --label 第二十七条
python scripts/caac_search.py "适航" --ocr --limit 2
```

## 2　实际运行配置

| 部分 | 已安装和验证的配置 |
| --- | --- |
| Python | CPython 3.12.12、uv 0.9.9。服务器 `.venv/` 为 Linux 环境，迁移的 Windows 虚拟环境保存在 `.dev/windows-venv/`。 |
| 依赖 | 从 [uv.lock](../../../uv.lock) 导出带哈希的清单，安装 109 个适用包，再按[语料依赖](../../../scripts/requirements-caac.txt)补装 10 个。119 个包通过兼容性检查。 |
| 服务端与编排 | FastAPI 0.166.0、Uvicorn 0.56.0、Pydantic 2.14.4、LangGraph 1.3.1。测试通过临时接口和最小工作流执行，未在公网启动问答服务。 |
| Neo4j | Docker Compose 项目 `caac-thesis`，容器 `caac-thesis-neo4j-1`。复用服务器已有的 Community 5.26.33 镜像，按摘要固定版本。Python 驱动 6.4.1。 |
| 数据库地址 | Bolt `bolt://127.0.0.1:17687`，浏览器 `http://127.0.0.1:17474/browser/`。仅监听服务器回环地址。数据库名为 `neo4j`。 |
| 存储 | SQLite 3.50.4。正式语料在 `data/caac/2026-12-15/corpus.sqlite3`。业务配置中的 `data/compliance.sqlite3` 是另一条路径。Chroma 1.5.9 采用嵌入式持久化，目录为 `data/chroma/`。 |
| 解析 | OpenJDK 17、OpenDataLoader PDF 2.5.25、PyMuPDF 2.2、python-docx 1.2.0、lxml 6.2.1。Ubuntu 使用 Tesseract 5.3.4 的简体中文和英文语言包，以及 bsdtar 3.7.2。 |

**隔离和资源。** 其他项目已占用默认 Neo4j 端口。毕设单独使用数据目录、日志目录、认证和网络，未停止其他项目或删除其数据。宿主机为 2 核、约 3.6 GiB 内存，容器限制为 1 GiB 和 1.5 核，初始堆 192 MiB、最大堆 384 MiB、页缓存 128 MiB。服务使用 `unless-stopped` 重启策略。安装后剩余磁盘空间约 20 GiB，首次批处理建议从 1 个工作进程开始。

**认证和访问。** 项目 `.env` 与 `.dev/linux/neo4j/auth` 权限均为 `600`。启动脚本从已有配置生成初始认证文件。数据已初始化时，修改环境文件不会自动修改数据库内的密码。不要提交密钥。需要在本机浏览器查看图数据库时，可用 SSH 转发上述两个端口，按 SSH 配置替换下方的主机别名。保持转发会话运行，在本机浏览器打开上表中的地址。

```powershell
ssh -N -L 17474:127.0.0.1:17474 -L 17687:127.0.0.1:17687 服务器别名
```

## 3　验收结果

| 检查 | 实测结果 |
| --- | --- |
| 开发环境 | FastAPI 请求、LangGraph 执行、SQLite 写入和读取、Word 生成和读取、真实 PDF 前两页提取、Neo4j 认证连接均通过。10 个 CAAC Python 模块均可导入。 |
| 数据集样例 | 在临时目录复跑第 04 篇的 48 条样例，保留两块跨页表格。RAR 样例读到 233 页 PDF。Linux OCR 从一张实际扫描页提取 22 行，仅验证识别流程。 |
| 图数据库 | [原 Q04 脚本](../../../scripts/check_q04.py)通过一跳和两跳查询。测试在独立事务内构造关系后回滚，检查未发现测试节点残留。 |
| 正式语料 | [语料自检](../../../scripts/server/check_corpus.py)从实际 SQLite 读取 4 条依据，校验正文与原件哈希，按偏移还原 6 个片段，通过两跳路径和证据回查。关系由开发样例指定，尚待实现自动抽取。 |
| 向量存储 | 临时向量集合的写入和版本过滤通过。另在正式 Chroma 目录中用两个进程测试持久化写入和重新打开查询，验收后只清理了测试集合。未生成全库语义向量。 |
| 在线模型 | 已配置百炼。服务器通过 OpenAI 兼容接口调用 `qwen-plus`，D22 结构化抽取校验通过。[试验范围与结果](../知识图谱/04-知识抽取方案设计.md)见第 7 节。 |

## 4　维护与待办

- [依赖同步脚本](../../../scripts/server/sync.sh)使用本机已有的 uv、托管 Python 3.12.12 和项目锁文件。依赖变更后在服务器执行 `bash scripts/server/sync.sh`。实际安装版本另存于 `.dev/linux/installed.txt`。
- [图数据库管理脚本](../../../scripts/server/graph.sh)使用[独立 Compose 配置](../../../scripts/server/compose.yaml)。数据库与日志位于 `.dev/linux/neo4j/data/` 和 `.dev/linux/neo4j/logs/`。这些路径、Chroma 和原始语料均需单独备份。避免清空服务器的 `.dev/` 或直接用 Windows 目录覆盖服务器。
- [一键自检](../../../scripts/server/check.sh)覆盖常规依赖、PDF、Neo4j、Q04、正式语料及单页 OCR。Q04 结果保存在 `.dev/linux/checks/q04.json`。RAR 和 48 条样例是本次另做的验收。
- [OCR 脚本](../../../scripts/caac_ocr.py)按系统选择引擎并保留引擎标记。[附件解析](../../../scripts/caac_extract.py)在 Ubuntu 使用 bsdtar。原有 Windows 路径保留，现有语料及 OCR 缓存未重建。
- 百炼配置可用 `.venv/bin/python -B scripts/check_bailian_extract.py` 离线检查。加 `--live` 将发送一条公开条文，可能产生费用。单独的 `python scripts/check_dev.py --model` 涉及工具和向量请求，本次未执行。
- 下一阶段建议用[四栏语料验收记录](../数据集/05-四栏原始文档与条款数据集构建及验收.md)中的待复核条文做抽取试验，先验证主体、动作、条件和版本，再扩展到批量入库。
