## 芦汀 · 本地合成对话引擎

给开发者的独立可运行样板。只使用虚构昵称、城市、街道、政策和站点。只在隔离的本机演示，禁止输入真实用户资料、联系方式、业务材料和真实密钥。程序只做信息确认、资料最小化和演示预约。不会为人打分、作出资格判断、排序、录取或淘汰。

### 最短复验路径

在解压根目录运行。Linux 非 root 账户，需要 Python 3.12、带 pgvector 的 PostgreSQL 16、Valkey Server 和 curl。安装依赖需要已有软件源或本地 wheel。没有网络时参考 [启动说明](docs/START.md)。

```sh
sha256sum -c SHA256SUMS
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --only-binary=:all: -r requirements.txt
python -m pip check
export PG_BIN="$(pg_config --bindir)"
export VALKEY_BIN="$(command -v valkey-server)"
python -B native.py verify
```

若多版本并存，手工将 PG_BIN 指向 16 版的 bin 目录，确保该安装具备 vector.control 和向量扩展。服务仅绑定回环地址。原生入口新建临时数据库和缓存，执行单元、curl、接口、隔离、故障、独立评分与签名接收测试，结束清理。测试失败会返回非零。建议看 [实测输出](evidence/native.txt) 和 [九项核对](docs/ACCEPTANCE.md)。

### 自己重放一次对话

运行 `python -B native.py serve`，待健康检查就绪，在另一个终端于根目录运行 `python3.12 -B tests/curl_demo.py 8198`。脚本真实调用 curl。它只在内存读取会话令牌，避免打印或将令牌放入命令行。另一端按 Ctrl+C 清理实例。

1. `POST /api/v1/agent/sessions`，JSON 为 `{"consent":true,"city":"岚汐","consent_version":"demo-v1"}`。拒绝同意不分配会话。响应包含 session_id 和单独的 X-Session-Token 响应头。
2. `POST /api/v1/agent/sessions/{id}/messages` 与该头配对，每轮只发 `{"text":"…"}`。依次尝试「小舟」「91 年 5 月」「住青帆街道某小区附近」「全织」「还没定」「下星期」「半年」。检查 7/7 进度、粗粒度街道、未知车辆值和复述。发送「确认」后才返回结构化 candidate。年龄检查使用固定 2026 年 12 月演示时钟。刚满 18 岁的临界月不索要日期，停止采集并交人工。
3. 任意收集节点可发送「转人工」。填到一半可问「到站要带什么材料？」并核对来源与版本，继续时保留原进度。最后可选可用站点，例如「预约r2」，再发送「取消预约」。站名、距离、名额和时段均为固定演示输入。
4. 未成年用例使用新会话，依次输入「小芽」「2011年11月」「继续」。应始终保持终止态，不再出现下一题。不要输入真实号码或证件。

### V2 容器复测状态

V1 的首次容器运行中，种子和建表任务正常退出，三个服务在容器内均健康，宿主机连接失败，未运行容器内全量验收或带卷重建。V2 保留内部网络，额外把 API 接到普通本地桥，仅向宿主机 127.0.0.1 发布 8198。原生复跑与 [配置静态检查](evidence/compose.txt) 已通过，容器路径需单独实跑。

请按 [启动与带卷重建](docs/START.md) 在全新隔离项目中操作。先确认 API 映射和宿主机健康，再在宿主机运行 `python3 -B tests/curl_demo.py 8198`，然后执行 `docker compose exec -T api python -B verify.py`。容器若无 curl，只跳过容器内的重复 curl，宿主机步骤不可省略。完成元数据复核前不要删除卷。

### 可查文件与实际边界

- `service/main.py` 实现同意、会话、调用编排、站点模拟、员工抽检、保险箱及事件端点。`service/dialog.py` 只解释演示范围内的口语和快捷选项。`service/storage.sql` 为本地表。`service/transport.py` 实现模型适配、脱敏、失败切换、调用耗时及签名事件。`docs/openapi.json` 对应运行中的 `/api/v1/openapi.json`。接口错误为 code 和 message。
- `service/knowledge.py` 导入 `fixtures/policy.csv`，使用 PostgreSQL 数组词项匹配和原生 pgvector 余弦检索。见 [知识库说明](docs/KNOWLEDGE.md)。不网络取材，不调用嵌入服务。只能回答两城四类示例主题。
- `tests/cases.jsonl` 和 `tests/build_cases.py` 可重建基准。`tests/client.py` 用实际 HTTP 发送 city 和逐轮 text。`tests/score.py` 持有期望值，服务无须读取测试文件。见 [样本分布](docs/CASES.md)。该集合用于回归，已根据开发时失败的口语问法扩充通用词表，不是未知流量盲测。
- Redis 协议由 Valkey 提供，演示昵称只短期映射到随机引用。模型只得到类别占位符。号码、证件不建立可逆映射。业务状态机使用本地结构化规则，模型只决定白名单中的引导风格。模型输出不直接成为政策答案或任何人员决定。
- `GET /api/v1/agent/quality/daily?day=YYYY-MM-DD` 返回 UTC 当日分类汇总、最多 20 条元数据样本和调用统计。员工端 Bearer JWT 由测试进程临时签发。`POST /api/v1/agent/dispatch` 为受控本机事件发送入口，单次最多 100 条。接收方查签名并按事件 ID 去重。没有常驻网络重试任务或外部收件人。
- 仅演示受控边界。员工身份提供者、真实保险箱、真实预约系统、生产数据保留和跨服务可靠投递需要另行接入。模拟账号、数据、向量、模型、政策与时钟都不能作为真实业务依据。详见 [范围和许可](docs/BOUNDARIES.md)。
