> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 货运单车泊位补能

货运单车车队调度员在处理带电池接口与停靠时长的补能请求时，需要获得附容量信号来源的可停靠充电位建议。本服务包含样本登记、变更发布、查询裁决和运行回执，适合在本地进行班次重放。

## 运行演示

使用 Python 3.11。从项目根目录运行以下命令。

```sh
export PYTHONPATH=src
python3 -m cargowatt demo
python3 -m cargowatt demo --degraded
python3 -m unittest
```

第二条演示发布迟到修订、隔离坏行和撤回旧条目，输出前后决定、采用的版本和退化原因。演示使用临时目录。若环境已预置 pytest，可再运行 `pytest -q`。日常操作可用 `publish`、`hold`、`rollback`、`outcome` 和 `find-charge` 子命令，参数接受 JSON 文件或标准输入。

### 公开主位与内部佐证

`sample_data/internal_ports_release.json` 登记同属 `counter-1` 实体的公开主位 `bay-main`（仅 dock-a）与角色受限的内部副本 `bay-inner`（携带已证实的 dock-c 桩口）。带电量请求 `sample_data/internal_ports_request.json` 以 `roles:["internal"]` 运行时，渲染主位仍是公开键 `bay-main`，内部桩口的驻留/功率证人附在其证据与 `primary_adjudication` 中；去掉 `roles` 的无权请求不见内部副本，得分、分差与过滤数与只有公开位时一致。发布 `sample_data/internal_ports_retire.json` 停办内部副本（epoch 前进）后，同一复核按新代际改判为 `no_match`，公开主位仍在登记中。

```sh
export PYTHONPATH=src
python3 -m cargowatt --state /tmp/cargowatt-internal publish sample_data/internal_ports_release.json
python3 -m cargowatt --state /tmp/cargowatt-internal find-charge sample_data/internal_ports_request.json
python3 -m cargowatt --state /tmp/cargowatt-internal publish sample_data/internal_ports_retire.json
python3 -m cargowatt --state /tmp/cargowatt-internal find-charge sample_data/internal_ports_request.json
```

## HTTP

```sh
docker compose up -d --build
curl -fsS http://127.0.0.1:18204/healthz
curl -fsS -H 'Content-Type: application/json' --data-binary @sample_data/register.json http://127.0.0.1:18204/releases
curl -fsS -H 'Content-Type: application/json' --data-binary @sample_data/request.json http://127.0.0.1:18204/find-charge
```

`GET /routes` 列出入口。两个本地 SQLite 数据库使用 WAL，容器将状态写入专用数据卷；宿主机端口仅监听本机。HTTP 面向受信任的运营调用方，角色声明由受信任的调用方提供，服务部署在受保护的本地网络中。调用方需先核验用户身份再传入相应角色。`GET /activity` 可查看代际和当天最近的决定编号。

- [接口契约](docs/SPEC.md)
- [模块与故障回归](docs/DEPTH.md)
