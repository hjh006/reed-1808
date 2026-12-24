# 在隔离环境复验

只使用包内虚构样本。两个入口都启用 `REED_FIXTURES=1`，允许测试捕获和模拟故障，仅供受控本地演示。请勿输入真实资料、挂载现存数据库、公开端口或接入外部模型。

## 原生运行

在项目根目录使用非 root 的 Linux 账号。需要 Python 3.12、已按照 `requirements.txt` 准备好的隔离 Python 环境、已安装兼容 pgvector 扩展文件的 PostgreSQL 16、Valkey Server 和可写的私有临时目录空间。没有预装依赖时，可在新建虚拟环境中从已核准的本地 wheel 目录安装。

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --no-index --find-links "$WHEEL_DIR" -r requirements.txt
```

把下方示例路径替换为实际绝对路径。`PG_BIN` 目录应包含 `initdb`、`postgres` 和 `pg_ctl`。不需要启动任何系统数据库或缓存服务。

```sh
export PG_BIN=/opt/pg16/bin
export VALKEY_BIN=/opt/valkey/bin/valkey-server
python -B native.py verify
```

入口启动独立数据库和缓存，等待 `GET /api/v1/health` 返回 HTTP 200，然后用同一解释器执行 `python -B verify.py`，转发输出及退出码。核验子进程超时 360 秒。若应用端口占用，改用 `python -B native.py verify --port 18198`。启动异常只给出失败阶段和错误类型，先核对扩展、版本、路径、权限及依赖，不要输出凭据排查。

交互演示时改用 `python -B native.py serve`，在本机打开 [健康检查](http://127.0.0.1:8198/api/v1/health) 和 [OpenAPI](http://127.0.0.1:8198/api/v1/openapi.json)。以 Ctrl+C 结束。每次启动均重新生成运行期密码和签名材料，使用两个临时高端口和独立的 `/tmp/reed-*` 目录。DB 管理员创建 vector 扩展，并赋予非超级用户应用角色在 public 建表的权限。API 仅使用应用角色。正常退出会关闭服务并清理本次临时目录。操作系统强制终止或断电可能留下资源，请仅排查该次演示所属进程和目录。

## Compose V2 复验路径

请在独立空目录使用 Docker Engine 28 或更新版本、Compose v2、Linux 容器和主机 Python 3。宿主机须有 curl，演示需要可用的基础镜像与安装包。以下为待执行步骤。只针对一次性项目，禁止复用任意现存服务、卷或真实资料。

```sh
export COMPOSE_PROJECT_NAME="reed-v2-$(date +%s)-$$"
docker compose config --quiet
docker compose up --build -d
docker compose ps -a
docker compose port api 8198
curl -q --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8198/api/v1/health
```

确认 seed、schema 退出 0，pg、cache、api 均健康，映射仅为 `127.0.0.1:8198`，健康响应为 `{"ok":true}`。未就绪先等待，120 秒仍无响应则停止并仅记录服务状态，不输出凭据或完整容器环境。服务名 pg、cache 和 schema 仅连接内部 island，seed 完全无网络。API 连接 island 和普通 local 桥。普通桥可能提供出站路由，回环绑定仅限制宿主机发布入口。应用模型与事件接收均固定使用回环模拟端点，禁止真实业务输入及外部模型。运行前可在隔离机预置所需镜像和依赖。

使用同一终端依次执行。任一步异常须停止验收并清理本次项目。宿主机 curl 创建的会话应在全验前存在。

```sh
set -eu
tmpdir=$(mktemp -d)
python3 -B tests/curl_demo.py 8198
docker compose exec -T api python -B verify.py
docker compose exec -T api python -B -m tests.retention before > "$tmpdir/before.json"
docker compose down
docker compose up -d
```

这里的 down 必须保留卷。等待上述状态与宿主机健康检查再次通过，先比较再创建新的会话。

```sh
test "$(docker compose port api 8198)" = "127.0.0.1:8198"
curl -q --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8198/api/v1/health
docker compose exec -T api python -B -m tests.retention after > "$tmpdir/after.json"
cmp "$tmpdir/before.json" "$tmpdir/after.json"
python3 -B tests/curl_demo.py 8198
```

检查八张表的计数和选定元数据摘要。Valkey 关闭 RDB 与 AOF，更新后旧别名不保证可解。测试在重建前写入无过期时间的合成标记，再确认新实例不包含该标记。不要导出卷、容器环境或临时密钥。最后在同一终端确认项目名正确，仅清除此项目。

```sh
docker compose down --volumes --remove-orphans
```
