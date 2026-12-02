# 手工装订封面板样块选配

梧岫装订工作室的四人封面配板组的纯后端工作流。每批纸板先测含水、回直、翘曲和板厚，再试糊选封面。单按硬度选板会漏过合页回弹，按全部六项逐板挑选费时，同批取样也会虚高留出效果。交接按整批纸板留出验证的低维轴、两项典型装订结果及按样册格式安排的试装切样单。

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18303/healthz
curl --fail http://127.0.0.1:18303/api/workflow
```

直接访问 API 使用端口 19303，通过网关使用 18303，PostgreSQL 映射至 17803。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `wuxiu-board-coupon-c18.json` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-bookbinding-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/cover-board-coupons` 定位 `wuxiu-board-coupon-c18.json`。自有批次通过 `POST /api/cover-board-coupons` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 偏最小二乘降维（PLS） 指标 `holdout_gap_mae_mm`。门槛为 ≤ 0.70，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18303/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-bookbinding-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/cover-board-coupons?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

纸板样块的六项量测与试装本的封面缝隙、合页反弹配对。以每个有多个批次的供应点的部分整批纸板为留出，PLS 在其他批次对纸板量测和两个试装指标做标准化与降维。载荷矩阵与样块低维得分供比较；发布检查完全留出的纸板批次平均缝隙绝对误差。两项试装指标任一恒定、组件数超过可用秩或没有足够训练和验证样板时打回。训练量程外和试装预测超界的板需要复测。

容量是本班可组装的封面样本数。平贴相册、口袋本、精装硬封面轮流取一块，分别按可接受缝隙、合页反弹和最小板厚决定条件。满足条件者按三项归一化裕度中的最小值挑安全空间最大的纸板。同一纸板批次只用一个切样名额，便于拿到不同批次的确认结果。输出每种格式的测试上限、已排数量和未排容量。

模拟样本来自 12 个批次，每批 15 个纸板样块。用默认组件数核验整批隔离，打乱样块次序后比较预测，复制测量列核查秩不足，提交零容量或超出批次总量的容量核对份数。

## 切样单复测对账与版式覆盖（班次新口径）

审批通过的 PLS 模型给出每块样块的缝隙、回弹预测后，本班按更严的留出对账口径重排切样单。规则内核在 `backend/src/domain/cutplan.py`，是不依赖数据库与 Web 框架的确定性纯函数；`POST /api/cut-reconciliation/report` 接收观测、获批 `artifact.records`、切样单回读文档、晚到复测台账与可选策略，返回完整对账与重排报告，`GET /api/cut-reconciliation/rules` 回读当前参数。

1. **成对误差加回**：误差对按 `有效实测（含复测更正）− 获批预测` 计算，两项始终成对；`预测 + 误差` 即加回后的当前有效缝隙/回弹对。默认双项误差带为缝隙 ≤ 0.70 mm（沿用 `holdout_gap_mae_mm ≤ 0.70` 的团队验收带）、合页反弹 ≤ 2.0°，可经策略参数覆盖；另提供按版式试验包络判定的 `gate_basis="envelope"` 交叉口径。
2. **九成有效试样**：每个整批留出批次（c18 为 `board-lot-01/05/09`，各 15 块）至少 90% 的误差对让两项同时达标才算有效批次；用整数精确比较 `passed*10 >= 9*n`，15 块时需 ≥14 对。
3. **晚到复测与冻结占用**：复测记录是 append-only 台账，按入账时间与序号折叠，支持任一时点回读。切样单中 `cut` 条目已裁，**永远占住原版式名额和纸板批次**；复测更正后失格的已裁块只从有效数扣减，不释放名额与批次。`planned` 未裁条目可自由更换样块与版式，不预先占批次。
4. **余位最大化版式覆盖**：已裁批次不可再用，最终计划每批限裁一块；`optimize_remaining` 用动态规划在“批次→版式”分配上精确最大化 `(最终有有效试样的版式数, 新排有效块数, 三项归一化裕度和)`，平局按 `(版式序, 批次, 样块)` 确定性打破。单块适配沿用 `decision.FORMATS` 的缝隙/反弹/最小板厚三条件与最小裕度口径。
5. **并发按入账先后**：`merge_ledger` 把审批、切样单回读、开裁、复测入账合并为按 `(UTC 时间, seq, 原始下标)` 排序的台账；每条已裁/补裁记录回读开裁时点之前已入账的复测给出判定，同一时刻以台账序号（入账先后）为准。开裁依据以切样单回读的 `basis`（run_id、输入 SHA-256、组件数、规划器）为准。

### c18 确定性演练与复算

`cd backend && python scripts/cut_reconcile_demo.py` 复用同一固定种子的 180 行观测与 components=2 获批结果（缝隙 MAE 0.165908），回读 `capacity=9` 的既有轮转切样单（前 5 块已裁、后 4 块为余位），构造 5 条晚到复测与 2 条补裁并发记录，产出仓库根目录 `cut-output/cut-report.{json,md}`（可用 `CUT_DEMO_OUTPUT` 或 `--output-dir` 改目录）。演练结论：三条留出批次经更正后均 15/15 达标；已裁 `QYD-C18-20261202-01-Q03`（`coupon-02-05` 缝隙更正 3.72 mm 超精装硬封面上限）与 `…-Q05`（`coupon-12-09` 反弹更正 16.60° 超口袋本上限）失格扣减但仍占批次；4 个余位重排为 `NEW-01 coupon-04-01/board-lot-04→pocket_book`、`NEW-02 coupon-03-06/board-lot-03→case_binding`、`NEW-03 coupon-07-07/board-lot-07→case_binding`、`NEW-04 coupon-11-10/board-lot-11→case_binding`，最终三种版式全部有有效试样（覆盖 3/3，达到上限）；补裁并发 4 单按入账先后回读依据后全部确认。DP 最优解已用独立穷举（4 个不同批次×3 版式）核对一致。

规则与 HTTP 契约测试在 `backend/tests/`（31 项，纯内核与 TestClient，不需要 PostgreSQL/Redis；运行 `cd backend && python -m pytest tests/`）。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `supplier` | 类别字符串 |
| `lot` | 类别字符串 |
| `board_mm` | 0.8–5 |
| `moisture_pct` | 2–13 |
| `bend_n` | 4–75 |
| `warp_mm` | 0–8 |
| `grain_delta_n` | 0–40 |
| `absorb_s` | 1–120 |
| `prototype_gap_mm` | 0–15 |
| `hinge_rebound_deg` | 0–50 |

调优字段为 `components`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本；`cutplan.py` 是切样单复测对账、九成批次门槛、台账并发顺序与版式覆盖最大化的纯规则内核。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询；`routes/cutplans.py` 与 `schemas/cutplan.py` 提供对账预览接口。
- `backend/scripts/cut_reconcile_demo.py` 用 c18 真实拟合结果走完整班次并生成 `cut-output/`；`backend/tests/` 覆盖规则边界与 HTTP 契约。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
