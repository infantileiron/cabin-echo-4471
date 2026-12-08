# 辙鸣铁史馆·蒸汽客车送风机共振复验

辙鸣铁史馆四人电机维护组用非载客台架给复原车厢送风机划试运转包络。总振幅均值会掩盖不同转速台阶、历史稀疏读数容易被当成合格、空载异常和轴频共振常被记成同一类。交接单分别给维护组、台架复验员和试运转负责人。

## 业务流程

1. 07:40 导出台架批次 hvac-bench-am.csv 并按风机规格归档。
2. 08:00 确认参考批次 ID 和三个转速档，当前测试件保持候查。
3. 08:20 生成每规格及转速台阶的联合密度包络。
4. 08:25 查阅 CE-02 的轴频对齐和高振幅证据。
5. 08:30 给 CE-03 补排两次相同档位复验，CE-05 补参考批次。
6. 08:40 签发试运转和隔离两类交接行，保留版本与复验结果。

按相同转速台阶比较径向振动、峰频相对轴频和分贝；标准化参数只从拟合集得到。在独立台架批次估计高斯混合低密度阈值。先应用台架振动上限和共振门槛，再按参考覆盖划派。包络记录校准分位区间及联合密度门线，仅供模拟试验台复测。

## 启动

```sh
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19547/healthz
```

示例配置启用模拟数据，适用于 localhost。API 文档位于
`http://127.0.0.1:19547/docs`。Python 必须为 **3.11.2**。
五个服务使用同一套 Compose，FastAPI 和计算 worker 共用 Python 镜像，
NGINX 提供本机 HTTP 入口，PostgreSQL 保存数据版本、计算和签审，Redis 提供 worker 唤醒与登录限流。

| 角色 | 演示账号 | 操作 |
|---|---|---|
| analyst | analyst@demo.local | 上传 CSV，提交异步计算 |
| reviewer | reviewer@demo.local | 查看审计，复核签发或退回 |
| viewer | viewer@demo.local | 查看数据、结果及签发清单 |

密码均为 `Yangfan-demo-2026`。通过 `POST /api/auth/login` 取得 JWT，
其余业务请求设置 `Authorization: Bearer <token>`。
`docker compose exec -T backend python -m scripts.seed_demo` 可重复初始化演示账号和快照。
独立部署时更新 `JWT_SECRET`、`DB_PASSWORD`，并将 `SEED_DEMO` 设为 `false`。

## 接口

| 流程 | 请求 |
|---|---|
| 读取字段与业务说明 | `GET /api/profile` |
| 读取样本版本和记录 | `GET /api/datasets`、`GET /api/datasets/{dataset_id}/rows` |
| 导入版本 | `POST /api/datasets`，请求体 UTF-8 CSV，头 `Content-Type: text/csv` 与 `X-Dataset-Name` |
| 提交计算 | `POST /api/runs`，JSON 为 `{"dataset_id":"…","options":{}}` |
| 轮询实算和查阅交接清单 | `GET /api/runs/{run_id}`、`GET /api/plans/{run_id}` |
| 记录复核 | `POST /api/plans/{run_id}/review`，JSON 为 `{"decision":"approved","note":"已核对明细"}`，退回用 `returned` |
| 导出已签发的工作清单 | `GET /api/plans/{run_id}/export` |
| 读取当天每台一行的交接清单 | `GET /api/checklist?date=2026-12-08`（缺省取当天） |
| 把某次成功计算幂等落入当天清单 | `POST /api/plans/{run_id}/checklist`（analyst） |
| 复验员提交单机复验结果 | `POST /api/checklist/{date}/units/{case_id}/submit`（reviewer） |
| 复核签发/发出当天清单 | `POST /api/checklist/{date}/issue`（reviewer；权限不足 403 拒绝发出） |
| 导出已签发的当天清单 CSV | `GET /api/checklist/{date}/export`（签发后可用） |

## 交接清单与本周复验位

计算结果的每个候选台固定输出**一行**，`items` 与 `/api/checklist`、CSV 导出同口径，
行内除原有 `action/evidence/log_density` 外新增：

- `direction` / `direction_label`：方向编码与中文方向，把过去混写的“密度偏低”拆开——
  `shaft_resonance`（轴频共振方向，含峰频对齐轴频而密度仅略低的边沿台，
  携带轴频/频谱分析仪、径向振动传感器、转速表、声级计）、
  `no_load_abnormal`（空载异常方向，同档位复验两次）、
  `vibration_limit`（振动超台架上限）、`range_exceeded`（读数超量程，单机隔离）、
  `reference_gap`（缺同规格同档位参考批）、`pass`（通过待试运复核）；
- `tools`：该方向应带的复验工具，避免复验员带错工具；
- `week_priority` / `this_week_first` / `due_date` / `deadline_label` /
  `deadline_consequence` / `slot_note`：本周唯一复验位的排序与期限。

本周决策（`checklist.decision` / `recheck_order`）按“截止日期早者优先、逾期后果
重者优先”生成：轴频台**周三前**不复验即停驶（`due_date` 为本周周三），
空载台**周四前**不复验即错过试运（本周周四）；只有一个复验位时
`selected_case_id` 指向轴频台（种子数据为 `CE-02`，空载台为 `CE-03`），
空载台顺延并提示另排窗口。日期可用 run 选项 `business_date`（`YYYY-MM-DD`）注入，
缺省取运行当天；`week_slots` 可调整复验位数（默认 1）。

稳定性与并发口径：

- 参考批按批次 ID 的稳定哈希划分拟合/校准角色（约 1/3 批次独立校准），
  新增正常参考批不改变已有批次角色；轴频方向由峰频/轴频对齐这一固定物理关系
  先行判定，因此“补进正常参考批后同一台不改判”有回归测试守护
  （`backend/tests/test_business_requirements.py`，`python -m pytest backend/tests -q`）。
- 某台读数超出有效量程时只生成该台的 `range_exceeded` 隔离行，
  其余台照常出方向；参考批中的坏读数剔除出拟合。
- 清单表以 `(day, case_id)` 为主键并 `ON CONFLICT DO UPDATE`：
  同一天重跑（含多个 run）只更新同一行，不新增重复行。
- 单机复验提交表 `unit_reviews` 同样以 `(day, case_id)` 为主键，
  两名复验员并发提交同一台时数据库唯一约束保证只落一行，
  落败请求收到 409。
- 发出清单必须具备 reviewer 复核权限，viewer/analyst 调用签发接口返回 403，
  匿名返回 401；未签发的清单导出返回 409。

规模预算：2,800 条、16 个参考批的单次 `calculate` 在本机（Python 3.11.2）
约 0.1 秒量级，冷进程（含解释器与 sklearn 导入）约 0.5 秒，峰值 RSS 约 125 MiB，
满足单次复算 ≤ 8 秒、峰值内存 ≤ 250 MiB。

数据导入按内容哈希去重。CSV 须包含下列字段和唯一的 `case_id`。
`cohort` 接受 `history`（参考或训练）和 `candidate`（待计算）。

| 字段 | 类型 |
|---|---|
| `fan_family` | category |
| `bench_batch` | category |
| `rpm` | number |
| `radial_mm_s` | number |
| `peak_hz` | number |
| `sound_dba` | number |

## 模型参数

- `tail_fraction` 校准尾部分位 0.03 至 0.30，默认 0.10
- `business_date` 清单业务日期 `YYYY-MM-DD`，默认运行当天；用于计算本周周三/周四复验期限
- `week_slots` 本周复验位数，默认 1（任务场景为只有一个复验位）

计算状态为 `queued`、`running`、`succeeded`、`failed`。
计算失败通过 run 的 `error` 返回，修正输入后可提交新 run。
种子由 `backend/src/business/demo.py` 生成，模型拟合与业务分流位于 `backend/src/business/`。
底层 API、存储和签审在 `backend/src/`，镜像启动与演示数据初始化位于 `backend/`。
本地开发可在 `backend/` 下安装 `requirements.txt`，设置 Compose 中的四个连接及认证变量并运行
`uvicorn src.main:app` 和 `python -m src.worker`。

停止栈用 `docker compose down`。项目采用 [MIT](LICENSE)。
