# 成长股筛选与历史检验（公开代码版）

本目录是一套可阅读、可复用的 A 股成长股筛选与历史检验代码，来自一项以公开财务数据为主的研究整理。**仓库只公开方法和代码，不分发行情、财务快照、缓存、结果 CSV、工作簿、PDF 或其他数据。** 代码中的输出文件名只是程序运行时生成的产物，不代表本仓库附带了结果；任何筛选结果都不构成投资建议。

公开版没有写死任何本机路径，也不包含原始研究中的特定公司名单、案例、人工核实金额或收益结论。原始快照中针对个别证券的代码迁移、更名、旧代码合并等特例已从通用逻辑中移除；如果使用者的数据存在这类情况，应在数据准备阶段统一证券身份后再运行。

## 1. 文件清单与作用

### 1.1 数据、面板与回测

| 文件 | 作用 | 主要输入 | 主要输出（都在输出根目录下） |
|---|---|---|---|
| `paths.py` | 统一解析 `GSI_DATA_DIR`、`GSI_OUTPUT_DIR` 及子目录 | 环境变量 | 不写文件 |
| `market.py` | 由参考快照构造证券主表、股本、指数日历和逐日对齐矩阵；生成月度选股面板的市场字段 | `raw/`、`clean/`、`daily/`、`factors/` | `cache/` 下的参考表、`raw/close/open/amount/flags.npy`、`market.npy`、`market.parquet`、`meta.parquet`；`结果/行情覆盖.csv`、`异常行情逐笔.csv`、`月线核对.csv` |
| `panel.py` | 读取季度三表，计算单季值、TTM、同比、质量指标、前瞻检验标签、公告反应与各项评分，生成基础盈利池面板 | 三表 parquet、`cache/market.parquet`、`cache/master.parquet`、`cache/display.parquet`、价格数组 | `cache/panel.parquet`、`cache/market.parquet` 的财务拼接结果；`结果/三表覆盖.csv`、`筛选漏斗.csv` |
| `backtest.py` | 冻结每期入选组合，按日线模拟换仓、停牌、涨跌停和费用；计算分批命中、净值与绩效 | `cache/panel.parquet`、价格数组 | `cache/observations.parquet`、`cache/*_pnl.parquet`；`结果/批次检验.csv`、`逐期入选及后验.csv`、`组合区间.csv`、`日净值.csv` 等 |
| `backtest.py` 中的 `trade` / `simulate` / `realised_prices` | 日频现金账户、逐日买卖与未成交挂单、事后标签价格和分段统计的实现 | 同上 | 同上；被 `test_research.py` 的无数据单元测试直接调用 |

### 1.2 检验、诊断与探索

| 文件 | 作用 | 主要输入 | 主要输出 |
|---|---|---|---|
| `evidence.py` | 对组合与对照做周期加权比较、分块重抽样区间、留出期收益敏感性和首次入选统计；生成当前快照的核验清单 | `observations.parquet`、`结果/批次检验.csv`、`结果/日净值.csv` | `结果/发现率汇总.csv`、`批次差异与区间.csv`、`留出收益敏感性.csv`、`首次入选.csv` 等 |
| `validate.py` | 检验提速规则（`APR`）的参数敏感性、公告日反应；整手资金压力测试；导出历史明细和复筛输入示例 | `observations.parquet`、`结果/探索_批次.csv`、`结果/探索_净值.csv`、价格数组 | `结果/提速_参数敏感性.csv`、`提速_整手压力.csv`、`成长与提速_历史明细.csv`、`复筛输入示例.csv` 等 |
| `checks.py` | 数据质量与保守性检查：时点字段、已消失公司、上市/披露过滤、命中与召回、财报整体滞后一年的压力检验 | `panel.parquet`、`observations.parquet`、`market.parquet`、行情与交易结果 | `结果/时点核查.csv`、`命中与召回.csv`、`晚一年且更新日已过.csv`、`旧信息收益.csv` 等 |
| `robustness.py` | 对已有规则做非重叠年度队列、后段现金重启、逐年剔除收益诊断；不重新拟合规则 | `observations.parquet`、价格数组 | `结果/非重叠年度队列.csv`、`后段现金重启.csv`、`现金重启_逐年排除.csv` |
| `selection_bias.py` | 在探索规则族上做分块重抽样的多重试验诊断，报告单规则与族内校正经验 p 值 | `结果/探索_净值.csv`、`结果/日净值.csv` | `结果/多重试验诊断.csv` |
| `explore.py` | 第一轮结果之后提出的探索性规则集合（`A/AP/AR/APR`、规模、估值分组等）及其收益、参数扰动和贡献测试；**只用于解释探索过程，不是新样本外验证** | `observations.parquet`、价格数组 | `结果/探索_*.csv`（批次、净值、完整结果、配对、区间等） |
| `extension.py` | 次级外推诊断：低流动性、较小市值但不在主池的观测 | `panel.parquet`、`market.parquet`、三表 | `结果/外推_未用股票时点.csv`、`外推_分期.csv` |
| `events.py` | 以公告后首个完整交易日替代月末截面的事件研究：检验信号是否只在更早的公告日有效 | `panel.parquet`、行情数组、股本、三表 | `cache/events.parquet`、`结果/公告日_事件结果.csv`、`公告日_分期.csv` |
| `revisions.py` | 可选的“人工原稿核实”和阈值余量诊断。公开版**不内置任何原稿金额**；没有自己的 `manual_audit` 输入时，只运行阈值余量部分 | `panel.parquet`、三表；可选 `manual_audit/` | `结果/提速_阈值余量.csv`；有输入时另有 `结果/原稿差异核实.csv` |
| `reproduce.py` | 固定历史快照的一键复现入口；可校验输入哈希或重建行情矩阵和面板；不联网 | `GSI_DATA_DIR` 与 `GSI_OUTPUT_DIR` 下的快照 | `结果/输入校验.csv` 及全部运行结果 |

### 1.3 独立复筛、采集与跟踪

| 文件 | 作用 | 主要输入 | 主要输出 |
|---|---|---|---|
| `scan.py` | **不依赖 pandas 的离线单期复筛器**（仅标准库）。输入一个完整合格盈利池的单期 CSV，按冻结规则输出成长排名、成长前40、提速等标记 | 单期完整合格池 CSV（20 个指定列） | 新 CSV（12 列）；已存在的输出文件会被拒绝覆盖 |
| `fetch.py` | 可选的东方财富数据中心三表采集：利润表、资产负债表、现金流量表，默认拉取 2007Q1—2026Q3；已有文件跳过 | 网络接口 | `GSI_DATA_DIR` 下的 `GINCOME_*.parquet`、`GBALANCE_*.parquet`、`GCASHFLOW_*.parquet` |
| `bars.py` | 可选的新浪公开日线采集，写入个股 parquet；依赖本地安装的 AkShare 内部解码函数和 `py_mini_racer` | `GSI_DATA_DIR/raw/industry.jsonl`、网络接口 | `GSI_OUTPUT_DIR/daily/<代码>.parquet` |
| `factors.py` | 可选的新浪复权因子采集，写入个股 JSON；停牌期间的送转影响由后续矩阵逻辑处理 | `GSI_DATA_DIR/raw/industry.jsonl`、网络接口 | `GSI_OUTPUT_DIR/factors/<代码>.json` |
| `test_research.py` | 单元测试：合成数据下的披露门槛与前向标签、现金账户执行、复筛器边界；另有需已编译面板或行情的跳过型测试 | 无数据可运行前 3 项；其余要求缓存 | 测试结果 |
| `tracking/track.py` | 跟踪实验：对原名单在新财报出现后的确认、恶化、维持、剔除与复核分组，比较不同持有规则；辅助观察“新报告是否能帮助排除公司”，不是新的选股规则 | `observations.parquet`、三表、价格数组 | 输出根目录 `tracking/` 下的 `原名单全程跟踪.csv`、`分批复核.csv`、`后段筛选效果.csv`、`账户对照.csv`、`后段净值.csv`、`同规则随机补位.csv` 等 |
| `tracking/compare.py` | 跟踪实验的事后对照：新名单、复核后名单、留仓等账户的分布对照，以及错杀/漏放归类 | `track.py` 生成的跟踪结果和 `observations.parquet` | `tracking/集中与留仓对照.csv`、`tracking/错杀和漏放.csv` |

> `explore.py`、`extension.py`、`events.py`、`robustness.py`、`selection_bias.py`、`tracking/` 都是历史检验或探索诊断。它们输出的概率、收益和排名只是研究记录，不是交易指令，也不是对未来的保证。

## 2. 环境变量与目录

代码不依赖本机绝对路径。用两个环境变量控制文件位置：

| 变量 | 含义 | 缺省值 |
|---|---|---|
| `GSI_DATA_DIR` | **输入数据根目录**，也存放复筛用的可选手工输入 | 本目录旁的 `./data` |
| `GSI_OUTPUT_DIR` | **派生文件和结果根目录** | 与 `GSI_DATA_DIR` 相同 |

相对环境变量值相对于当前工作目录解析（建议在本目录运行）；`paths.py` 和各脚本使用 `pathlib.Path` 拼接，不再读取其他地方写死的路径。`data/` 和 `output/` 已列入 `.gitignore`。

目录逻辑（缺省两者相同；也可以把它们分到两个位置）：

```text
GSI_DATA_DIR/                         # 输入（你自行准备）
  GINCOME_<报告期>.parquet
  GBALANCE_<报告期>.parquet
  GCASHFLOW_<报告期>.parquet
  raw/industry.jsonl
  raw/equity_history.jsonl
  clean/hs300_tr.csv
  clean/g_q.parquet                   # 首次构造名称/行业显示表需要
  clean/g_px_raw.parquet              # 可选：月线核对用
  manual_audit/                       # 可选：自己的原稿核实输入
  inputs/                             # 可选：手工增量快照（本包不使用；单期复筛直接用 CSV）

GSI_OUTPUT_DIR/                       # 派生；不纳入版本控制
  cache/                              # 编译后的参考表、数组、面板
  结果/                               # CSV 诊断与回测输出
  daily/                              # bars.py 的日线；market.py 读取
  factors/                            # factors.py 的复权因子；market.py 读取
  tracking/                           # 跟踪实验 CSV
  reports/                            # 非本包必需；如有外部报告文件，reproduce 的清单可哈希
```

首次用原始输入重建时，`GSI_OUTPUT_DIR` 下不能已有旧的 `cache/panel.parquet` 等不兼容快照；建议给它一个独立位置。若只是复用别人算好的缓存，把对应目录整体放到 `GSI_OUTPUT_DIR` 即可。`cache/`、`daily/`、`factors/` 属于计算结果，不应提交到代码仓库。

### 2.1 PowerShell 示例

```powershell
$env:PYTHONIOENCODING = "utf-8"
$env:GSI_DATA_DIR = ".\data"
$env:GSI_OUTPUT_DIR = ".\data"
python -m py_compile (Get-ChildItem -Recurse -Filter *.py | ForEach-Object FullName)
python test_research.py
```

### 2.2 Bash 示例

```bash
export GSI_DATA_DIR=./data
export GSI_OUTPUT_DIR=./data
python -m py_compile *.py tracking/*.py
python test_research.py
```

历史计算使用的参考版本为 Python 3.10.10、NumPy 2.2.6、pandas 2.3.3、PyArrow 23.0.1；`fetch.py` 还需 `requests`，`bars.py` 还需 `akshare`、`py_mini_racer`、`requests`，`factors.py` 还需 `requests`。只运行标准库复筛器 `scan.py` 时不需要这些第三方包。

## 3. 数据契约

以下字段是从消费代码反推的最低要求；数据生产方可以提供额外列。**所有文件均为使用者自行取得的数据，仓库不分发、也不承诺存在这些文件。**

### 3.1 季度三表快照（`GSI_DATA_DIR` 根目录）

`panel.load()` 固定按 `2007-03-31` 到 `2026-09-30` 的 **79 个季度末**读取，三张表每张必须恰好有 79 个匹配 `GINCOME_*.parquet`、`GBALANCE_*.parquet`、`GCASHFLOW_*.parquet` 的文件（`assert len(files)==79`）。文件名用报告期末日期，例如 `GINCOME_2026-09-30.parquet`。每个文件是同一报告期、多家公司的 parquet。

| 表 | 快照必需的报告字段（进入计算的字段） | 说明 |
|---|---|---|
| `GINCOME_*.parquet` | `SECUCODE`、`REPORT_DATE`、`NOTICE_DATE`、`UPDATE_DATE`、`ORG_TYPE`、`TOTAL_OPERATE_INCOME`、`OPERATE_COST`、`PARENT_NETPROFIT`、`DEDUCT_PARENT_NETPROFIT` | 累计金额，单位元；`NOTICE_DATE` 是三表口径下的披露/公告日，`UPDATE_DATE` 用于修订风险提示；同一报告期一行一证券 |
| `GBALANCE_*.parquet` | `SECUCODE`、`REPORT_DATE`、`NOTICE_DATE`、`UPDATE_DATE`、`TOTAL_ASSETS`、`TOTAL_PARENT_EQUITY`、`TOTAL_LIABILITIES`、`ACCOUNTS_RECE`、`INVENTORY`、`CONTRACT_LIAB`、`SHARE_CAPITAL` | 期末余额，单位元；`SHARE_CAPITAL` 被读入重命名，当前核心评分只用资产、权益、负债、应收、存货和合同负债 |
| `GCASHFLOW_*.parquet` | `SECUCODE`、`REPORT_DATE`、`NOTICE_DATE`、`UPDATE_DATE`、`NETCASH_OPERATE`、`CONSTRUCT_LONG_ASSET` | 累计金额，单位元；经营净现金流是质量评分和现金标签的核心字段 |

约定：

- 代码取 `SECUCODE` 的前 6 位；`REPORT_DATE` 转成季度；`NOTICE_DATE` 与 `UPDATE_DATE` 转日期。公告日晚于或等于报告日的记录，在 `panel.load()` 中会把公告日/修订日置为不可用（当季新披露应在报告日之后）；日期缺失会阻断九季可见性条件。
- 同一证券、同一季度必须唯一（`assert z.index.is_unique`）；`ORG_TYPE` 缺失或不是 `通用` 的公司不能进入基础池（金融类报表）。输入应保留历史退市/暂停上市公司的行；不要只保留今天仍上市的公司。
- 研究窗口固定，**不会自动延伸**。要用更长窗口，需同步修改 `market.py` 的 `END`、`months()`，`panel.py` 的季度范围和文件数断言，`bars.py` 等处的固定日期；这会改变研究快照，不能和原结果混用。公开版保留原窗口和规则参数。

### 3.2 参考数据（`GSI_DATA_DIR/raw`、`GSI_DATA_DIR/clean`）

| 文件 | 格式与必需字段 | 消费方式 |
|---|---|---|
| `raw/industry.jsonl` | JSON Lines：`code`、`name`、`em2016`、`csrc`。`em2016` 用联字符分段，代码取第 2 段作为行业；`code` 补足 6 位 | `market.reference()` 生成 `cache/master.parquet`，含 `code,name,sector,csrc`；也是 `bars.py`、`factors.py` 默认的代码清单来源 |
| `raw/equity_history.jsonl` | JSON Lines：`SECUCODE`（前 6 位为代码）、`END_DATE`、`TOTAL_SHARES` | `market.reference()` 生成 `cache/shares.parquet`（字段 `code,day,shares`）；只保留股本 > 0、同一代码同一日去重后的记录 |
| `clean/hs300_tr.csv` | `date`、`close`；为沪深 300 全收益/基准序列，`date` 按日期解析 | `market.reference()` 过滤到 `2009-01-01`—`2026-11-27`，生成 `cache/index.parquet`；`calendar()` 再取 `2011-01-04` 起，并剔除 `0101` 和 `2018-06-18` |
| `clean/g_q.parquet` | `code`、`name`、`industry`、`report` | 首次且 `cache/display.parquet` 不存在时读取；为名称补全和 `未分类` 公司的行业回退提供显示参考；按 `report` 保留每代码最新一行 |
| `clean/g_px_raw.parquet` | 可选。行为月末截面日期，列为 6 位证券代码，值为月度原始收盘参考 | 存在时与重建的月末收盘核对，在 `结果/月线核对.csv` 记录误差 > 0.011 的观察数 |

除上述字段外，代码不读取包含个人身份、账户或登录凭据的任何文件；不要把这些内容放进数据目录。

### 3.3 行情与复权派生输入（`GSI_OUTPUT_DIR/daily`、`factors`）

`daily/<代码>.parquet` 至少包含：`date`、`open`、`close`、`high`、`low`、`amount`、`prevclose`。日期单调、逐证券唯一；`amount` 为成交额，`open`/`close` 为原始未复权价。`bars.py` 用新浪接口生成这些文件，并截到 `2026-12-18`；若你自己准备，可使用任意合规来源，字段和单位必须一致。

`factors/<代码>.json` 为 JSON 数组，每项至少含 `d`（除权/复权生效日期）和 `f`（正数乘法因子）；`market.tape()` 按日期对齐并换算为逐日复权倍数。复权因子缺失并不直接使公司出池，但会影响价格连续性、停牌标记和异常跳变记录。

`market.tape()` 对每个代码要求一份日线（和可选的因子文件），没有日线的公司记为 `missing`；它对停牌/复牌和涨跌停方向只做代码中写明的近似（例如主板 10%、科创/改革后创业板 20%、特殊 5% 情形；连续 60 个市场交易日无成交后记为 0）。这些是**研究假设**，不是交易所逐日规则的重建。

### 3.4 `revisions.py` 的可选手工输入

只想运行阈值余量诊断时不需要任何人工输入。要运行原稿核实部分，请在 `GSI_DATA_DIR/manual_audit/` 放入自己的数据（文件格式在 `revisions.py` 文件头注释中给出）：

- `original_audit.csv`：`code,report,group,status,rev,earn,core`；
- `manual_overrides.csv`（可选）：`code,report,page,rev,earn,core`。

`code` 为 6 位；`report` 可为 `2020Q3` 或日期；金额为累计口径。公开仓库不提供这些表及其任何行。

### 3.5 输出与派生表

`cache/` 是重建中间结果，不是发布数据：包括 `master.parquet`、`shares.parquet`、`index.parquet`、`display.parquet`、`meta.parquet`、`panel.parquet`、`observations.parquet`、`events.parquet`，以及 `raw/close/open/amount/flags.npy`、`market.npy`、`market.parquet` 和若干 `*_pnl.parquet`。这些都是可由输入重建的缓存，删除后重跑即可（代价是耗时）。

`结果/` 下的 CSV 由 `export()` 以 UTF-8 BOM 写出。除 `test_research.py` 的合成测试外，所有结果都只对实际输入数据成立，**本仓库不附带**。`tracking/` 的结果由 `tracking/track.py`、`compare.py` 运行后生成，也只在输出根目录，不在代码目录。

## 4. 运行顺序

1. **准备环境与数据**：安装依赖、设置环境变量，按上面的契约把三表、参考快照、行情和复权文件放好。
2. **可选采集（会联网，非必需）**：
   ```powershell
   python fetch.py                 # 下载三表快照到 GSI_DATA_DIR；已有文件跳过
   python bars.py                  # 下载日线到 GSI_OUTPUT_DIR/daily；可追加代码参数
   python factors.py               # 下载复权因子到 GSI_OUTPUT_DIR/factors；可追加代码参数
   ```
   这些地址是公开接口的出处示例，接口可能限流、变更或受使用条款约束；运行前请自行确认合规，不要绕过验证或频率限制。已有合规数据时不要运行采集脚本。
3. **构造输入矩阵**：
   ```powershell
   python market.py                # reference -> tape -> mkt_data；写 cache/ 和结果/行情覆盖等
   python panel.py                 # 三表 + market.parquet -> cache/panel.parquet
   ```
   `market.py --features` 会跳过 `tape()`、只做 `mkt_data()`；只有已存在完整 `cache/index.parquet`、`master.parquet` 等和行情数组时才适用。
4. **基础验证**：`python test_research.py`。无任何数据时，合成数据测试应通过；其余测试按 `skipUnless` 跳过。也可以直接 `python -m unittest -v test_research`。
5. **历史回测**：
   ```powershell
   python backtest.py              # 生成 observations、组合区间、净值和交易明细
   python evidence.py
   python checks.py                # limits -> pool_strength -> lagged
   python explore.py
   python events.py
   python validate.py
   python extension.py
   python selection_bias.py
   python robustness.py
   python revisions.py             # 无 manual_audit 输入时只跑阈值余量
   ```
   顺序不能随意调换：`evidence.py` 和 `validate.py` 读取 `backtest.py` 的输出；`validate.py` 的发布部分读取 `explore.py` 的探索表；`events.py` 读取 `panel.parquet` 和行情矩阵。`reproduce.py` 按这个依赖顺序自动运行。
6. **跟踪实验**：
   ```powershell
   python tracking/track.py
   python tracking/compare.py
   ```
   `track.py` 把 CSV 写到 `GSI_OUTPUT_DIR/tracking/`；`compare.py` 从同一个目录读回。
7. **一键复现与完整性校验**：
   ```powershell
   python reproduce.py --check       # 按上次得到的 结果/输入校验.csv 校验当前输入文件哈希
   python reproduce.py --rebuild     # 重建行情矩阵、面板，跑单元测试和所有检验
   python reproduce.py --check       # 重建后再次校验
   ```
   `--rebuild` 固定要求 237 个季度 parquet（79×3）、至少 5568 个日线文件和至少 5400 个因子文件；不满足会明确失败，而不是悄悄缩样本。`--check` 不证明数据商没有错误，只用于检测快照是否变动。`reproduce.py` 不会访问网络，也不会导入原文语料模块或 PDF 抽样模块；`reports/` 中若存在 PDF 仅是可选哈希对象，不是运行必需。

## 5. 规则摘要（只写方法，不含当前名单）

### 5.1 截面、证券池和基础盈利池

- 每年在 **4 月 30 日、8 月 31 日、10 月 31 日**（自然月末，遇非交易日取该月最后交易日）形成 3 个信号截面，分别对应一季报、中报、三季报；共 45 个截面（2012—2026）。研究价格终点固定在 `2026-11-27`，不随当前日期延伸。
- 证券池在信号时点要求：普通企业报表（`ORG_TYPE == "通用"`，排除金融类）；上市满 **2 年**；月末有正的开盘/收盘/成交额；过去 20 个市场交易日至少 **15 日**有成交，且成交额中位数 **≥ 2,000 万元**；月末最后交易时刻总市值 **≥ 20 亿元**。证券主表和股本必须按信息可得时点构造，不能用今天的幸存公司回填过去。
- 最近连续 **9 个季度**的利润表、资产负债表、现金流量表均有公告日期且最晚公告日不晚于截面日；归母净资产 > 0；TTM 营业收入、TTM 归母净利润、TTM 扣非归母净利润均 > 0。`eligible` 的合取条件见 `panel.financial()`，`pool = live & eligible`。
- `updated`（数据商更新日）晚于截面日只作为 `late_update` 审计标记；原始公开研究并未拥有完整的“当时版本”数据库，使用时必须另行取得或冻结原始披露版本，不能把最新快照的修订值当作当时已知。

### 5.2 单季差分、TTM 与同比

- 输入是年初至报告期的**累计数**。单季值 = 本期累计 − 年内上一期累计；一季报直接取；二季报减一季报，三季报减中报，年报减三季报。`panel.py` 只有年内差分和四季滚动，不会跨年把不同年度累计数相减来伪造季度值。
- TTM = 最近四个单季合计；TTM 同比 = 本期 TTM ÷ 上年同期 TTM − 1，分母必须为正；单季同比同理，分母为 0 或负数时该同比留空，不把扭亏变为“无限增长”。
- 关键字段：`g_rev` 单季营收同比，`g_core` 单季扣非同比，`g_earn` 单季归母同比，`t_rev`、`t_core`、`t_earn` 为对应 TTM 同比；`y_rev/y_core/y_earn` 为年初至今累计同比；`minr` 为近四个单季营收同比的最小值；`core_inc = (TTM 扣非 − 上年同期 TTM 扣非) / 上年同期总资产`。毛利率用 TTM 营业成本/营收计算，`dgm` 为较上年同期 TTM 毛利率的变化（小数，0.03 即 3 个百分点）。`roe` 分母为期初、期末归母权益均值；`cfa = TTM 经营净现金流 / 期末总资产`；`cash = TTM 经营净现金流 / TTM 归母净利润`（分母须 > 0）。
- `panel.score()` 的同日横截面百分位：对每个指标在当期全部合格池内取从低到高的百分位，多个指标取算术平均；缺失项在排名中赋中性 0.5。这是排序方法，不引入未来收益率。

### 5.3 基础池与成长前 40

- **基础池（`screen`）**：`g_rev > 0`、`g_core > 0`、`t_rev ≥ 0.10`、上年 TTM 扣非 `past4core > 0`，并叠加 `eligible` 条件。`earn40`、`triple`、`single`、`low`、`trend` 等是代码中的对照/诊断分组，不是基础池本身。
- **G 增长分**：`mean(percentile(g_rev), percentile(t_rev), percentile(minr), percentile(t_core), percentile(core_inc))`。
- **Q 质量分**：`mean(percentile(roe), percentile(cfa), percentile(cash), percentile(dgm))`。
- **M 市场反馈分**：`mean(percentile(mom), percentile(reaction))`。`mom` 为截面日前六个月复权回报；`reaction` 为公告相对反应。
- **成长分**：`0.55 × G + 0.30 × Q + 0.15 × M`。在基础池内降序（同分按代码升序）取前 **40** 家为 `growth` / `成长前40`。这只表示本规则下的研究名单，不保证收益。
- `V`（扣非收益率和经营现金流收益率的平均百分位）只用于单独的 `garp` 价格约束对照：`0.40G + 0.25Q + 0.10M + 0.25V`；与主成长分不是同一个分数。

`reaction` 的计算（`panel.reaction()`）：对每个公司取本期三表最晚公告日，设其当日或之后第一个交易日为窗口首日，以首日前一交易日复权收盘为基准，结束不晚于截面日、最多取到首日后第 3 个交易日；用该窗口的个股复权价格倍数除以同日“当日有成交且上一交易日有估值”的股票等权市场倍数，再减 1。窗口无效或缺失时不通过依赖它的条件。公告日只到“日”，无法区分盘前盘后，这一限制必须在解读反应时保留。

### 5.4 提速名单的五条（第二轮探索规则）

在基础池与 `eligible` 之上，`validate.apr()` 要求以下条件**同时**成立：

1. **市值**：`20 亿元 ≤ 总市值 < 200 亿元`。20 亿元是基础池的证券池约束，200 亿元是提速规则新增的上限；不是流通市值。
2. **TTM 收入与基数**：`10% ≤ TTM 收入同比 t_rev < 50%`，且上年 TTM 扣非为正（`past4core > 0`，同时由基础池 `screen` 保证）。`t_rev` 必须可计算。
3. **单季收入增速在上行**：`当季单季收入同比 g_rev > 上一季收入同比 last_rg`，并且 `g_rev > TTM 收入同比 t_rev`。两者比较的是同比增速，不是营收的季度环比金额。
4. **单季扣非增速**：`当季单季扣非同比 g_core > 25%`，且分母（上年同季扣非）必须为正、可计算。
5. **公告相对反应为正**：`reaction > 0`，窗口定义见 5.3。没有公告反应时不通过；另在 `validate.py` 的敏感性表里检验“去掉反应”的版本，不能把去掉反应后的名单和主名单混为一谈。

五个条件对应代码中的 `z.screen & (z.t_rev < .5) & (z.g_rev > z.t_rev) & (z.g_rev > z.last_rg) & (z.g_core > .25) & (z.cap < 2e10) & (z.reaction > 0)`；其中基础池已包含当年扣非、收入同比为正、上年基数等门槛。`提速` 标签与 `成长前40` 可以同时出现，但它们是**两套用途不同的规则**：前者是选股研究中的探索规则，后者是事先定义的基础排序名单。

### 5.5 历史兑现和模拟口径

- `hit`（一年）：从信号季度起往后四个季度，合计营收同比至少 20%、合计扣非同比至少 25%，且四个季度中至少三个季度营收同比为正；不满足、缺数或已消失按失败处理。`hit2` 为两年期版本（两年营收和扣非均需达到各自复合门槛）。`delayed_hit` 是把同一标签错后一季的敏感性口径。它们只在信号后数据够了才非空；`label_ends()` 对超过 60 个市场交易日无成交/消失的情况计入失败，避免把退市当删除。
- `backtest.py` 每月末信号后按 `ENTRIES` 定义在次月第 2 个交易日开盘换仓，目标为入选股票等权，持有到下一次调仓；买入成本 0.20%、卖出成本 0.30%，另做成本翻倍和延迟 5 个交易日的压力。停牌、开盘接近涨停或跌停、未成交挂单、卖不掉时等待可卖开盘；停牌持有用最后复权价记账，连续 60 个市场交易日无成交记零，复牌按实际恢复。现金收益为零，不加杠杆、不做大盘择时。整手压力见 `validate.lots()`。
- 分段在 `backtest.py`：早段/隔离/留出分别对应固定的前 18 个截面、随后 6 个、再后 21 个（留出为 2020 年 5 月后）；这些是事后观察窗口，不应把探索后的规则说成独立盲测。任何性能数字只在完整数据上由使用者复现，仓库不预置。
- `tracking/track.py` 的 `confirm/red/quality/keep` 是“新财报是否确认增长、是否出现应收/存货恶化、是否维持或应剔除”的跟踪分组；`compare.py` 的比较是事后账户对照，不改变主规则。

## 6. 公开版相对内部快照的改动

- 所有硬编码数据路径、输出路径改为 `GSI_DATA_DIR` / `GSI_OUTPUT_DIR`（`paths.py` 统一，`market.py`、`bars.py`、`factors.py`、`fetch.py`、`panel.py` 等使用）。
- 移除了个别真实证券的姓名/代码特殊覆盖、旧代码跳过、代码别名、日线合并、发布时证券代码重映射等内部快照特例；`scan.py` 的复筛、`backtest.py` 的金融规则和阈值未改。原始研究中的证券代码迁移必须在输入层解决。
- `revisions.py` 移除了八条手工原稿金额（属于未公开原始数据，不应复制）；改为读取用户自己的 `manual_audit` 输入；无输入时只运行不含人工值的阈值余量部分。
- `reproduce.py` 不再导入 `corpus.py`、`audit_sample.py` 或 PDF 核验脚本；`checks.py`、`validate.py` 等保留的方法逻辑和阈值没有改变。`test_research.py` 的固定真实事件检查和特定代码存在性断言已删改，替换为不依赖特定公司的事件段通用检查。
- `tracking/compare.py` 删除了一个写死的年化比较常数和私有结果的样本行数断言，改为对“新名单随机八席”对照组中位数动态计算高于参考的比例。
- 未复制：`corpus.py`（依赖第三方原文全文）、`audit_sample.py`（抽样核对名单）、`verify_pdf.py`（公告 PDF 查询与回源，依赖私有原件/网络）、`workbook.py`（生成含内部结果的 Excel 工作簿）、`四项能力/`、`跟踪实验/journal.py`（跟踪台账）以及任何报告原文、数据、缓存、CSV/xlsx/PDF 结果。公开 README 因此不点名任何个股、不复述入选名单或当前信号。

## 7. 测试与已知局限

### 7.1 已做的无数据验证

- 全部 21 个 Python 文件用 `python -m py_compile` 编译通过（本目录另含 `paths.py`）。
- 在 `GSI_DATA_DIR`、`GSI_OUTPUT_DIR` 指向空临时目录时，`python test_research.py`：3 项合成测试通过，3 项数据依赖测试按 `skipUnless` 跳过。跳过项分别是：全部批次复筛对照（需要 `cache/panel.parquet`）、前视字段稳定性（需要完整行情/面板）、停牌调整（需要 `cache/close.npy` 等数组）。
- 因为将 `backtest.py` 的导入期数据读取改为“有 `cache/index.parquet` 才初始化 `CAL/ENTRIES`”，无数据的合成测试可以导入并运行；有完整数据时 `CUTS/CAL/ENTRIES` 的值与原实现一致。
- 未下载任何数据，未运行需要真实行情的回测；任何需要数据的输出都没有在本公开目录留下。

### 7.2 必须一起读的局限

- **历史检验不是前瞻预测。** 所有命中、收益、净值和分段检验都是对固定历史快照的研究；没有交易推荐，也不保证未来复现。早段/隔离/留出是事后分段，并非完整的样本外实验设计。
- **提速是看过首轮结果后的探索。** 它在第二轮被提出并检验，不能包装成事先注册、独立盲测或已证实的超额收益；多重探索、参数扰动和风格暴露都需要一起读。`explore.py`、`extension.py`、`events.py` 等的结论同样只能算探索或诊断。
- **快照不是完整时点数据库。** 公告/更新日、追溯修订、财报重述、股本生效日、除权因子和停牌日期都有来源误差；`updated` 字段在最新快照里可能整体晚于历史截面日。没有完整历史原始版本时，不能声称已消除前视或幸存偏差。九季三表可见性、旧代码、遷址/更名、退市和长期停牌的处理都是近似。
- **行业分类、证券池与市场规则是近似的。** `market.py` 的涨跌停/停牌/复牌规则、成交额和市值过滤、成交费用和延迟都采用固定近似，未重建逐日逐股涨跌停价、退市清算、分红税、融资约束、冲击成本和真实排队。整手、小盘和低流动性结果的容量有限；历史回测的容量外推需要独立验证。
- **样本与数据选择偏差。** 原始参考快照可能只覆盖当时可取得的历史证券，金融/特殊报表公司被排除，北交所不在主研究池；使用其他数据源时，代码迁移、同股不同代码、合并报表和负基数都会改变结果。不要把本代码直接套用到未按同一契约准备的数据，再把输出解释为同口径研究。
- **无数据时代码的边界。** `scan.py` 是独立复筛器，但仍要求输入是**完整基础池**；删行、只输入想买的几只或自行修改阈值都会改变横截面百分位和排名，结果不能与冻结规则比较。`fetch.py`、`bars.py`、`factors.py` 是历史采集来源示例，不是数据质量保证，也不承诺接口仍可用；使用数据必须遵守各数据源条款和当地法律。
- **未包含原始研究中的公司核对与业务判断。** 任何业务核验、原稿 PDF 阅读、会计判断和最终取舍都是研究过程的一部分，本仓库不复制这些材料，也不构成投资顾问服务。
