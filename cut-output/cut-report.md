# 梧岫装订 c18 切样单复测对账与版式覆盖最大化演练报告

- 情景：wuxiu-board-coupon-c18.json · 2026-12-02 白班（+08:00）确定性演练
- 数据：`wuxiu-board-coupon-c18.json`（fixture 种子 76919，180 行 / 12 批次）；输入 SHA-256 `be1c9e12f1fd89c2…`
- 获批模型：PLS(components=2)，留出缝隙 MAE **0.165908 mm** ≤ 0.70，回弹 MAE 0.964419°；run `run-c18-pls-c2-be1c9e12` 已批准
- 批次有效口径：>= 90% (exact integer compare passed*10 >= 9*n; n=15 -> >=14)；双项误差带 缝隙 ≤ 0.7 mm、反弹 ≤ 2.0°
- 版式包络：flush_album（缝隙≤2.7，反弹≤20.0，板厚≥2.5）；pocket_book（缝隙≤3.2，反弹≤16.0，板厚≥2.05）；case_binding（缝隙≤3.5，反弹≤19.0，板厚≥2.3）
- 名额：切样单容量 9，已裁 5，余下可重排 4；每批限裁一块

## 1. 留出批次的成对误差与九成达标判定

误差对方向为 `有效实测(含复测更正) − 获批预测`；成对加回 `预测 + 误差` 恢复当前有效口径的缝隙/回弹。每批 15 对，至少 14 对双项同时在带内。

| 留出批次 | 供应点 | 双项达标对 | 达标率 | 所需最少 | 有效试样 | 未达标误差对 |
|---|---|---|---|---|---|---|
| `board-lot-01` | BARK | 15/15 | 100.0% | 14 | ✅ 有效 | — |
| `board-lot-05` | FIBER | 15/15 | 100.0% | 14 | ✅ 有效 | — |
| `board-lot-09` | LINEN | 15/15 | 100.0% | 14 | ✅ 有效 | — |

复测更正后的三条留出批次均为 15/15。更正明细见台账与第 3 节。

## 2. 版式包络口径交叉核对（加回值 vs 各版式试验包络）

若把“两项达标”直接按版式包络解释，下表为复测更正**后**有效加回值的 90% 双项达标对数（仅缝隙+反弹两项；板厚在选块时作为第三条件）；单元格括号给出更正前计数，可对照晚到复测的影响。主结论采用题面“误差对”口径，本矩阵保证两种解释均可复算：

| 批次 | flush_album | pocket_book | case_binding |
|---|---|---|---|
| `board-lot-01` | 8/15· | 6/15· | 13/15· |
| `board-lot-05` | 8/15· | 8/15· | 13/15· |
| `board-lot-09` | 7/15· | 7/15·（更正前 6） | 12/15· |

## 3. 入账台账（复测与裁切并发按入账先后排序）

| 序号 | 时间(+08) | 事件 | 单据/记录 | 样块 | 说明 |
|---|---|---|---|---|---|
| 1 | 08:50:00 | `model_approved` | `run-c18-pls-c2-be1c9e12` | — | reviewer 批准：holdout_gap_mae_mm=0.165908 ≤ 0.70 |
| 2 | 09:00:00 | `order_readback` | `QYD-C18-20261202-01` | — | 回读 capacity=9 切样单作为开裁依据 |
| 3 | 09:06:00 | `cut_opened` | `QYD-C18-20261202-01-Q01` | coupon-08-03 | 已裁开裁：flush_album / board-lot-08 |
| 4 | 09:12:00 | `cut_opened` | `QYD-C18-20261202-01-Q02` | coupon-06-09 | 已裁开裁：pocket_book / board-lot-06 |
| 5 | 09:18:00 | `cut_opened` | `QYD-C18-20261202-01-Q03` | coupon-02-05 | 已裁开裁：case_binding / board-lot-02 |
| 6 | 09:24:00 | `cut_opened` | `QYD-C18-20261202-01-Q04` | coupon-10-07 | 已裁开裁：flush_album / board-lot-10 |
| 7 | 09:30:00 | `cut_opened` | `QYD-C18-20261202-01-Q05` | coupon-12-09 | 已裁开裁：pocket_book / board-lot-12 |
| 8 | 10:12:00 | `retest_posted` | `RET-20261202-01` | coupon-01-02 | 留出批次 board-lot-01 晚到复测：合页反弹更正，误差对回到 2.0° 带内 |
| 9 | 10:18:00 | `retest_posted` | `RET-20261202-02` | coupon-05-14 | 留出批次 board-lot-05 晚到复测：合页反弹更正，误差对回到带内 |
| 10 | 10:26:00 | `retest_posted` | `RET-20261202-03` | coupon-09-13 | 留出批次 board-lot-09 晚到复测：合页反弹更正，误差对回到带内 |
| 11 | 10:40:00 | `retest_posted` | `RET-20261202-04` | coupon-02-05 | 已裁 Q03（精装硬封面 case_binding）复测缝隙更正为 3.72mm，超过 3.50mm 上限 |
| 12 | 10:52:00 | `retest_posted` | `RET-20261202-05` | coupon-12-09 | 已裁 Q05（口袋本 pocket_book）复测反弹更正为 16.60°，超过 16.0° 上限 |

## 4. 切样单回读与已裁冻结对账

回读单据 `QYD-C18-20261202-01`，开裁依据 run `run-c18-pls-c2-be1c9e12`（SHA-256 `be1c9e12f1fd89c2…`，components=2）。已裁条目冻结原版式名额与纸板批次；晚到复测更正后重判有效性，失格扣减有效数但不释放占用。

| 切样单号 | 状态 | 样块 | 批次 | 版式 | 更正后裕度 | 最终有效 | 失格原因 | 并发先后判定 |
|---|---|---|---|---|---|---|---|---|
| `QYD-C18-20261202-01-Q01` | cut | `coupon-08-03` | `board-lot-08` | flush_album | +0.1868 | ✅ | — | `no_concurrent_correction` |
| `QYD-C18-20261202-01-Q02` | cut | `coupon-06-09` | `board-lot-06` | pocket_book | +0.1966 | ✅ | — | `no_concurrent_correction` |
| `QYD-C18-20261202-01-Q03` | cut | `coupon-02-05` | `board-lot-02` | case_binding | -0.0629 | ⛔ 失格 | gap_over_limit | `cut_before_late_retest` |
| `QYD-C18-20261202-01-Q04` | cut | `coupon-10-07` | `board-lot-10` | flush_album | +0.1523 | ✅ | — | `no_concurrent_correction` |
| `QYD-C18-20261202-01-Q05` | cut | `coupon-12-09` | `board-lot-12` | pocket_book | -0.0375 | ⛔ 失格 | rebound_over_limit | `cut_before_late_retest` |
| `QYD-C18-20261202-01-Q06` | planned | `coupon-07-07` | `board-lot-07` | case_binding | +0.2230 | ✅ | — | `—` |
| `QYD-C18-20261202-01-Q07` | planned | `coupon-11-14` | `board-lot-11` | flush_album | +0.1096 | ✅ | — | `—` |
| `QYD-C18-20261202-01-Q08` | planned | `coupon-09-05` | `board-lot-09` | pocket_book | +0.0988 | ✅ | — | `—` |
| `QYD-C18-20261202-01-Q09` | planned | `coupon-05-12` | `board-lot-05` | case_binding | +0.1462 | ✅ | — | `—` |

对账汇总：已裁 **5** 块，有效 **3** 块，失格扣减 **2** 块（`QYD-C18-20261202-01-Q03`、`QYD-C18-20261202-01-Q05`）；已裁批次占用 `board-lot-02`、`board-lot-06`、`board-lot-08`、`board-lot-10`、`board-lot-12`；冻结有效覆盖版式 `flush_album`、`pocket_book`。

## 5. 余下名额重排：版式覆盖最大化（每批限裁一块）

可用余位 4，DP 精确分配新排 **4** 块（未填满 0）；目标 `(有效版式数=3, 新排块数=4, 裕度和=0.754252)`。已裁占用批次 `board-lot-02`、`board-lot-06`、`board-lot-08`、`board-lot-10`、`board-lot-12` 不再参与；每批至多一块。

| 新裁单号 | 样块 | 批次 | 版式 | 三项最小裕度 | 留出批次门槛 | 复测依据 |
|---|---|---|---|---|---|---|
| `NEW-01` | `coupon-04-01` | `board-lot-04` | pocket_book | +0.1784 | 训练批次（模型拟合批） | 原始量测/加回一致 |
| `NEW-02` | `coupon-03-06` | `board-lot-03` | case_binding | +0.1667 | 训练批次（模型拟合批） | 原始量测/加回一致 |
| `NEW-03` | `coupon-07-07` | `board-lot-07` | case_binding | +0.2230 | 训练批次（模型拟合批） | 原始量测/加回一致 |
| `NEW-04` | `coupon-11-10` | `board-lot-11` | case_binding | +0.1861 | 训练批次（模型拟合批） | 原始量测/加回一致 |

版式覆盖明细：

| 版式 | 冻结有效切单 | 新排切单 | 是否有有效试样 |
|---|---|---|---|
| flush_album | `QYD-C18-20261202-01-Q01`, `QYD-C18-20261202-01-Q04` | — | ✅ 是 |
| pocket_book | `QYD-C18-20261202-01-Q02` | `NEW-01` | ✅ 是 |
| case_binding | — | `NEW-02`, `NEW-03`, `NEW-04` | ✅ 是 |

## 6. 补裁并发回读（复测与裁切按入账先后）

| 补裁单 | 样块/批次/版式 | 开裁(+08) | 并发复测 | 入账 vs 开裁 | 开裁时复判 | 处置 |
|---|---|---|---|---|---|---|
| `NEW-01` | `coupon-04-01`/`board-lot-04`/pocket_book | 11:20:00 | — | `no_concurrent_retest` | ✅ 达标（裕度 +0.1784） | 按入账先后以更正后依据开裁，复判仍达标，凭补裁单确认 |
| `NEW-02` | `coupon-03-06`/`board-lot-03`/case_binding | 11:28:00 | `RET-20261202-06` @11:24:00 | `retest_first_by_ledger_order` | ✅ 达标（裕度 +0.1589） | 按入账先后以更正后依据开裁，复判仍达标，凭补裁单确认 |
| `NEW-03` | `coupon-07-07`/`board-lot-07`/case_binding | 11:35:00 | `RET-20261202-07` @11:35:00 | `same_timestamp_ledger_seq_decides_retest_first` | ✅ 达标（裕度 +0.2230） | 按入账先后以更正后依据开裁，复判仍达标，凭补裁单确认 |
| `NEW-04` | `coupon-11-10`/`board-lot-11`/case_binding | 11:42:00 | — | `no_concurrent_retest` | ✅ 达标（裕度 +0.1861） | 按入账先后以更正后依据开裁，复判仍达标，凭补裁单确认 |

补裁阶段台账（11:00 后）：

| 序号 | 时间(+08) | 事件 | 单据 | 样块 |
|---|---|---|---|---|
| 13 | 11:20:00 | `cut_opened` | `NEW-01` | coupon-04-01 |
| 14 | 11:24:00 | `retest_posted` | `RET-20261202-06` | coupon-03-06 |
| 15 | 11:28:00 | `cut_opened` | `NEW-02` | coupon-03-06 |
| 16 | 11:35:00 | `retest_posted` | `RET-20261202-07` | coupon-07-07 |
| 17 | 11:35:00 | `cut_opened` | `NEW-03` | coupon-07-07 |
| 18 | 11:42:00 | `cut_opened` | `NEW-04` | coupon-11-10 |

## 7. 最终结论

- 有效留出批次：`board-lot-01`、`board-lot-05`、`board-lot-09`（每个批次 ≥90% 误差对双项达标）。
- 已裁冻结 5 块：有效 3，失格扣减 2（`QYD-C18-20261202-01-Q03`、`QYD-C18-20261202-01-Q05`）；失格块仍占原版式名额与纸板批次。
- 余位重排新裁 4 块：`NEW-01`→pocket_book(`coupon-04-01`/board-lot-04,m=+0.1784)、`NEW-02`→case_binding(`coupon-03-06`/board-lot-03,m=+0.1667)、`NEW-03`→case_binding(`coupon-07-07`/board-lot-07,m=+0.2230)、`NEW-04`→case_binding(`coupon-11-10`/board-lot-11,m=+0.1861)
- 最终有有效试样的版式：**`flush_album`、`pocket_book`、`case_binding`**（三种版式全覆盖，覆盖率 3/3，为该名额下的最大值）。
- 补裁并发 4 单按入账先后回读依据并确认：`NEW-01`、`NEW-02`、`NEW-03`、`NEW-04`。

> 三条留出批次 `board-lot-01`、`board-lot-05`、`board-lot-09` 经复测更正后双项误差对达标率均为 15/15（≥九成），均为有效试样批次；已裁 5 块中 2 块（`QYD-C18-20261202-01-Q03`、`QYD-C18-20261202-01-Q05`）经晚到复测更正后失格，仍占原版式名额与纸板批次、有效数扣减为 3；余下 4 个名额在未占用批次中精确重排，新排 4 块（`NEW-01`→pocket_book(`coupon-04-01`/board-lot-04,m=+0.1784)、`NEW-02`→case_binding(`coupon-03-06`/board-lot-03,m=+0.1667)、`NEW-03`→case_binding(`coupon-07-07`/board-lot-07,m=+0.2230)、`NEW-04`→case_binding(`coupon-11-10`/board-lot-11,m=+0.1861)），最终有有效试样的版式为 `flush_album`、`pocket_book`、`case_binding`（三种版式全部覆盖，达到上限 3）；补裁并发 4 单按入账先后回读开裁依据，全部凭更正后依据确认。

> 本报告由 `backend/scripts/cut_reconcile_demo.py` 调用 `src.domain.cutplan` 确定性生成；规则测试见 `backend/tests/test_cut_domain.py`，可 `cd backend && python -m pytest tests/` 复算。
