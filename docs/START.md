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

## Compose 复验路径

以下是容器操作步骤。容器构建、镜像拉取与运行结果须在目标环境另行验证。需要支持健康依赖与一次性初始化服务的 Docker Compose v2、Linux 容器、可用的镜像与构建依赖。请在独立、空白的 Compose 项目下运行，避免复用其他项目的卷。

```sh
docker compose up --build -d
docker compose ps -a
```

等待 seed 与 schema 均退出 0，pg、cache 与 api 显示 healthy 后执行。

```sh
docker compose exec -T api python -B verify.py
```

仅 API 端口映射至主机回环地址 8198。内部网络中的数据库与缓存不发布端口。seed 和 schema 只用于初始化。应用以 UID 10001 运行，仅挂载只读的应用配置卷。密钥与数据库卷会跨普通容器重启保留，缓存关闭落盘。不要导出或分享卷、配置文件、容器环境快照。

测试结束后，仅在这个独立演示项目根目录清理本项目容器、数据及运行期凭据卷。

```sh
docker compose down -v
```
