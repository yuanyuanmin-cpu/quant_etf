# D策略基线交接 2026-06-09

**Handoff ID：** `HANDOFF_D_RULEC_CLEAN_BASELINE_20260609`  
**对应里程碑：** `D_RULEC_CLEAN_BASELINE_20260609`  
**用途：** 新对话接手量化ETF项目时的启动上下文  
**主策略规格书：** `docs/d_strategy_current_v1.md`  
**数据契约：** `docs/data_contract.md`  

## 新对话启动口径

新对话开始时，先阅读本文，再阅读：

```text
/home/yuan/quant_projects/quant_etf/docs/d_strategy_current_v1.md
/home/yuan/quant_projects/quant_etf/docs/data_contract.md
```

当前不要从旧实验继续发散。所有后续研究都必须以`D_RULEC_CLEAN_BASELINE_20260609`为比较基线，单独立项、单独输出、单独写decision memo。

## 当前基线

当前D策略本体为：

```text
D策略 = MA200牛熊判断 + 20日动量轮动 + RuleC_clean过热降仓
牛市池 = 510300 / 510500 / 159915
熊市池 = 518880 / 511010
RuleC_clean = 所有牛市ETF距离自身MA200 > 25%时半仓目标ETF、半仓511010
```

当前讨论中的“纯D”指：

```text
100%资金运行 D + RuleC_clean
不叠加SB1
```

`D70/SB30`、`D80/SB20`、`D100`只是组合层资金比例不同，D策略内部规则相同。

## 核心规则摘要

### 数据口径

- 使用正式TDX日线parquet：`/home/jovyan/data/processed/tdx_daily/`
- `510500`必须使用官方份额折算修正后的价格。
- `510500`官方调整记录在`data_pipeline/price_adjustments.py`。
- 每次重建parquet后检查：`/home/jovyan/data/processed/tdx_daily/tdx_price_adjustments.csv`

### 牛熊判断

```text
510300 close >  MA200 -> 牛市
510300 close <= MA200 -> 熊市
```

趋势状态只看`510300`，不看目标ETF自身是否在MA200上方。

### 动量选择

```text
动量窗口 = 20个交易日
目标ETF = 当前模式ETF池中20日涨跌幅最大者
```

牛市池：

```text
510300 / 510500 / 159915
```

熊市池：

```text
518880 / 511010
```

熊市池补充规则：

```text
若518880和511010的20日动量均为负，强制选择511010。
```

### RuleC_clean

```text
OVERHEAT_CHECK_ETFS = ["510300", "510500", "159915"]
OVERHEAT_THRESHOLD = 25%
OVERHEAT_POSITION = 50%
DEFENSIVE_ASSET = 511010
```

执行逻辑：

```text
若目标ETF距离自身MA200 > 25%：
    D账户 = 50% 目标ETF + 50% 511010
否则：
    D账户 = 100% 目标ETF
```

注意：RuleC_clean只在换仓建仓时检查，不在持仓中途主动调仓。

### 止损与持仓

- 当前主目标ETF单日`close-to-close`跌幅`<= -7%`触发止损。
- 止损是单日极端波动止损，不是按本次建仓价计算的累计持仓亏损。
- 当日新建仓的主目标ETF不参与当日止损判断；从建仓后的下一交易日开始检查。
- 止损后次日开盘切到熊市防守池，在`518880/511010`中选20日动量更强者。
- 最小持仓为10个交易日。
- 单日止损和牛熊状态切换可以打破10日最小持仓限制。
- 止损触发并买入防守资产后，重新受10日最小持仓约束；即使`510300`仍在MA200上方，也不提前返回牛市池。
- 趋势切换可以打破10日最小持仓，但不打破T+1成交约束。
- 信号按T日收盘生成，T+1开盘执行。
- 止损监控应区分`daily_stop_signal_count`和`daily_stop_exit_count`，正式行为统计优先使用实际退出次数。

## 当前定版绩效

正式数据口径：2015-01-01至2026-06-08，TDX parquet含`510500`官方折算修正。

| 组合 | 年化 | MDD | MDD区间 | Sharpe | Calmar |
|---|---:|---:|---|---:|---:|
| D100 | 23.06% | -16.58% | 2021-02-10~2021-03-10 | 1.11 | 1.39 |
| D90/SB10 | 22.13% | -16.13% | 2021-02-10~2021-03-10 | 1.11 | 1.37 |
| D80/SB20 | 21.12% | -15.63% | 2021-02-10~2021-03-10 | 1.10 | 1.35 |
| D70/SB30 | 20.01% | -15.26% | 2015-06-12~2015-09-29 | 1.09 | 1.31 |

压力窗口：

| 组合 | 2015 | 2018 | 2021 | 2022 | 2024 |
|---|---:|---:|---:|---:|---:|
| D100 | -14.09% | -12.89% | -16.58% | -7.57% | -16.28% |
| D80/SB20 | -14.85% | -11.98% | -15.63% | -7.15% | -15.56% |
| D70/SB30 | -15.26% | -11.49% | -15.05% | -6.95% | -15.09% |

当前客观结论：

- D100最简单，收益效率最高，是当前最值得作为主候选继续研究的形态。
- D80/SB20是心理舒适度更高的折中版本。
- D70/SB30在新数据口径下偏保守，额外降低的MDD有限，但牺牲了更多CAGR。

## 关键发现

### 510500是此前MDD偏高的核心根因

早期RuleC_clean只检查`510300`和`159915`，`510500`因为2015年价格断点未纳入过热检查。后来确认：

```text
2015-06-08 系统切到510500
510500当时距离自身MA200约 +83.76%
旧规则没有检查510500，导致满仓暴露
```

修复`510500`数据并纳入RuleC_clean后：

```text
2015-06-08 持仓变为 50% 510500 + 50% 511010
该段D策略损失约 -9.37%
若满仓510500，该段约 -18.12%
```

所以MDD改善主要来自数据治理和RuleC覆盖范围修复，不是新风控overlay。

### 复杂overlay实验暂时不是主线

已经归档：

| 实验 | 状态 | 结论 |
|---|---|---|
| `D_risk_throttle_v1` | no-go | 波动率缩仓能压MDD，但CAGR、换手和鲁棒性不过关。 |
| `defense_fallback_v1` | no-go | 简单cash fallback破坏D策略防守逻辑，MDD反而更差。 |

后续不要直接沿着这两个实验继续写代码。若要重启，必须重新立项并预先锁定规则和通过门槛。

## 数据质量状态

已关闭的数据质量检查：

| ETF | 状态 | 备注 |
|---|---|---|
| `510300` | clean | 无可疑断点。 |
| `159915` | clean | 2024-09/10急涨急跌为真实市场事件。 |
| `518880` | clean | 2026-02-02 `-10.00%`已人工确认是真实市场波动。 |
| `511010` | clean | 无可疑断点。 |
| `511260` | clean | 无可疑断点。 |

当前唯一登记的官方价格调整：

```text
510500 2015-04-15 份额折算
adjustment factor = 1 / 0.28032483 = 3.567290132665023
```

## 重要文件

| 用途 | 路径 |
|---|---|
| D策略规格书 | `/home/yuan/quant_projects/quant_etf/docs/d_strategy_current_v1.md` |
| 数据契约 | `/home/yuan/quant_projects/quant_etf/docs/data_contract.md` |
| D70/SB30旧执行文档 | `/home/yuan/quant_projects/quant_etf/docs/execution_rules_d70_sb30_v1.md` |
| TDX转parquet | `/home/yuan/quant_projects/quant_etf/data_pipeline/tdx_daily_to_parquet.py` |
| 官方价格调整注册 | `/home/yuan/quant_projects/quant_etf/data_pipeline/price_adjustments.py` |
| RuleC_clean生产回测 | `/home/yuan/quant_projects/quant_etf/strategy/etf_momentum_rule_c_clean.py` |
| HTML每日助手 | `/home/yuan/quant_projects/quant_etf/tools/etf_daily_assistant.html` |

重要输出：

| 内容 | 路径 |
|---|---|
| RuleC_clean生产回测 | `/home/yuan/quant_projects/quant_etf/exports/research/etf_momentum_rule_c_clean_production_510500_v2/` |
| 511010代理511260敏感性 | `/home/yuan/quant_projects/quant_etf/exports/research/etf_momentum_rule_c_clean_production_510500_v2_proxy511010/` |
| 510500数据修复实验 | `/home/yuan/quant_projects/quant_etf/exports/research/rulec_510500_datafix_v1/` |
| 正式链路验证 | `/home/yuan/quant_projects/quant_etf/exports/research/rulec_510500_formal_pipeline_v1/` |

## 复现命令

WSL环境缺少pandas时，在容器内运行：

```bash
docker exec quant_jupyter sh -lc "cd /home/jovyan/work/quant_etf && python3 strategy/etf_momentum_rule_c_clean.py --output-dir exports/research/etf_momentum_rule_c_clean_production_510500_v2"
```

`511010`代理`511260`敏感性：

```bash
docker exec quant_jupyter sh -lc "cd /home/jovyan/work/quant_etf && python3 strategy/etf_momentum_rule_c_clean.py --pre-bond-proxy-code 511010 --output-dir exports/research/etf_momentum_rule_c_clean_production_510500_v2_proxy511010"
```

## 后续研究候选

### D_expanded_bull_pool_v1

这是当前最自然的下一项研究，但要先立项，不要直接改生产策略。

建议预注册：

```text
baseline = 510300 / 510500 / 159915
expanded_v1 = 510300 / 510500 / 159915 / 588000 / 512880
sensitivity = 用588200替换588000
```

候选ETF预检结论：

| ETF | 结论 |
|---|---|
| `588000` | 起始2020-11-16，无>30%跳变，适合作为科创代表。 |
| `588200` | 起始2022-10-26，无>30%跳变，但样本较短，适合敏感性测试。 |
| `512880` | 起始2016-08-08，无>30%跳变，适合作为证券ETF代表。 |
| `512100` | 2022-09-05存在约+176%跳变，未修复前排除。 |
| `159949` | 数据干净，但与`159915`重叠较高，暂不优先。 |

建议硬规则：

- 新ETF至少上市满200个交易日后才允许进入排名。
- 所有牛市ETF都必须纳入RuleC_clean过热检查。
- 不允许看到回测结果后再改入池规则。
- 必须对比`D_RULEC_CLEAN_BASELINE_20260609`。

建议输出：

- 总绩效表。
- 年度收益。
- 压力窗口：2015、2018、2021、2022、2024。
- 换手次数和年化换手率。
- 数据覆盖与跳变检查。
- decision memo：pass / no-go / hold。

## 工作边界

- 不要直接改写`docs/d_strategy_current_v1.md`里的基线规则，除非是在写新的生产切换记录后明确替换基线。
- 不要把`defense_fallback_v1`或`D_risk_throttle_v1`的旧逻辑悄悄带回生产脚本。
- 不要在未修复`512100`数据断点前把它加入扩展池。
- 不要把SB1季度再平衡逻辑混入D策略本体。SB1是组合层，不是D策略内部规则。
- 不要为了追求更低MDD而事后调参。新实验必须先锁定规则、门槛和样本范围。

## 建议新对话第一步

如果继续优化，先新建立项文档：

```text
/home/yuan/quant_projects/quant_etf/docs/research_d_expanded_bull_pool_v1.md
```

再写脚本：

```text
/home/yuan/quant_projects/quant_etf/strategy/d_expanded_bull_pool_v1.py
```

第一步不要跑参数优化，只比较：

```text
baseline D100
expanded_v1 D100
expanded_v1 sensitivity with 588200
```
