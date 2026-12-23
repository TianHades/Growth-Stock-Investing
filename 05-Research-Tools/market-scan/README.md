# 全市场行业宽度扫描（公开代码版）

本目录是一套离线优先的 **沪深北 A 股单季行业宽度扫描器**。它把同一报告期、同一信息截止日可得的公司三表拼接起来，按行业统计：

- 单季营业收入同比高增（缺省门槛 ≥ 15%）的公司占比；
- 单季扣非归母净利润金额较上年同季改善的公司占比；
- 单季毛利率较上年同季提升的公司占比（仅适用非金融报表）；
- 单季经营净现金流较上年同季改善的公司占比；
- 上述可用分量的简单均值、行业样本数和排名。

它的用途是形成**研究线索**：观察哪些行业的增长、盈利、毛利率和现金流的改善同时较多，以及样本量是否足够。`breadth_score`、`breadth_rank` 和任何行业汇总都**不是收益预测、估值判断或买入建议**，也不能替代对具体公司的业务、合同、应收、存货、资本开支和价格的核实。

本目录只复制代码和配置，不含任何实际行情、财务快照、缓存、CSV 结果、工作簿或研究结论。原内部版的批次说明中含当期行业摘要，未复制进公开仓库；本 README 只写方法和数据契约，不列任何截面排名、优先跟踪名单或具体公司案例。

## 1. 文件

| 文件 | 作用 | 是否联网 |
|---|---|---|
| `scan.py` | 主扫描器：`run` 读取/校验报表与证券池、计算公司单季指标、过滤不可比、按行业聚合、写出 CSV 与 manifest；`verify` 校验已写出的批次 | 否，只读本地文件 |
| `fetch_extra.py` | 可选补数：从东方财富公开接口抓取当前证券列表和指定报告期的利润表/现金流量表快照，写入输出根目录的 `cache/eastmoney/<fetch-date>/` | 是，仅人工显式运行 |
| `fetch_profiles.py` | 可选补数：为北交所及本地缺失代码抓取 F10 基本资料（名称、EM2016 二级行业、上市日），写 `profiles_supplement.parquet`；运行时还要求同目录已有 `bse_list.parquet` | 是，仅人工显式运行 |
| `config.json` | 批次、报告期、截止日、阈值、金融行业清单、同样本环比映射和代码别名配置 | 否 |
| `.gitignore` | 忽略缓存、数据、输出、归档和暂存目录 | 否 |

公开版没有包含原目录的 `扫描说明.md`、批次结果目录、`cache/`、`_archive/`、输入报表或行业排序。`fetch_extra.py`、`fetch_profiles.py` 是采集来源示例，不是数据分发；其接口、字段和可用性可能变化，使用前应自行确认数据源条款和当地法律。

## 2. 路径与环境变量

所有脚本在任意当前工作目录下都可运行，路径来自环境变量，不写死本机绝对路径：

| 变量 | 缺省值 | 含义 |
|---|---|---|
| `GSI_DATA_DIR` | 本目录旁的 `./data` | 输入数据根目录：季度报表、`inputs/`、`master.parquet`/`meta.parquet` 的来源根下的报表；`config.json` 的 `local_data`、`inputs_dir` 相对于它解析 |
| `GSI_OUTPUT_DIR` | 等于 `GSI_DATA_DIR` | 派生文件根目录：`cache/eastmoney/<snapshot>/`、`<batch>/` 批次输出、`_archive/`、`_staging_*/`；`config.json` 的 `master`、`meta` 相对于它解析 |

缺省使用 `GSI_DATA_DIR` 且 `GSI_OUTPUT_DIR` 与其相同时，目录形状为：

```text
<项目目录>/                         # scan.py、config.json 等
  data/                             # 缺省 GSI_DATA_DIR（被 .gitignore 忽略）
    GINCOME_*.parquet               # 本地季度利润表
    GCASHFLOW_*.parquet             # 本地季度现金流量表
    inputs/                         # 可选：手工离线增量快照，优先于本地与 cache
    cache/
      master.parquet                # 证券主表：code,name,sector,csrc
      meta.parquet                  # code,last,ipo
      eastmoney/
        <snapshot>/
          profiles_supplement.parquet
          bse_list.parquet
          GINCOME_*.parquet         # 可选：只补本地缺失代码
          GCASHFLOW_*.parquet
    2026Q2/                         # 批次输出（GSI_OUTPUT_DIR 下）
      公司.csv
      行业.csv
      说明.md
      manifest.json
    2026Q3/
      ...
    _archive/                       # --replace 时归档旧批次
```

- 如果只设置了 `GSI_DATA_DIR`，则输出也在该目录内，便于把整个工作数据目录放在版本库之外。
- 如把 `GSI_OUTPUT_DIR` 指到另一处，`master`、`meta` 也必须在 `GSI_OUTPUT_DIR` 下的相对位置可找到；也就是说，这与“从已有工作缓存读取参考表”的场景一致。
- 相对环境变量值相对于调用时的当前目录解析；建议在本目录运行。`data/`、`output/`、`cache/`、`inputs/`、`_archive/` 等已列入 `.gitignore`。

PowerShell 示例：

```powershell
$env:PYTHONIOENCODING = "utf-8"
$env:GSI_DATA_DIR = ".\data"
$env:GSI_OUTPUT_DIR = ".\data"
python scan.py --help
```

Bash 示例：

```bash
export GSI_DATA_DIR=./data
export GSI_OUTPUT_DIR=./data
python scan.py --help
```

历史扫描使用的环境为 Python 3.10+，依赖 `pandas`、`numpy`、`pyarrow`（读写 parquet）；可选的 `fetch_extra.py`、`fetch_profiles.py` 还需要 `requests`。`scan.py` 自身离线，不调用网络。

## 3. 数据契约

### 3.1 `config.json`

当前公开配置是固定的研究快照参数，不是实时行情配置：

```json
{
  "version": "1.0.0",
  "snapshot": "2026-12-21",
  "local_data": ".",
  "master": "cache/master.parquet",
  "meta": "cache/meta.parquet",
  "inputs_dir": "inputs",
  "batches": {
    "2026Q2": {"report_date": "2026-06-30", "cutoff": "2026-08-31"},
    "2026Q3": {"report_date": "2026-09-30", "cutoff": "2026-10-31"}
  },
  "alias": {},
  "growth_threshold": 0.15,
  "small_sample_n": 10,
  "financial_sectors": ["银行", "非银行金融", "保险", "证券", "多元金融", "互联网金融", "金融服务", "期货"],
  "qoq_previous": {"2026Q3": "2026Q2"},
  "round_digits": 6
}
```

- `snapshot` 是补数缓存子目录标签，也是报告/修订风险对应的快照日期。
- `batches` 里每个键是批次名，`report_date` 是报告期末，`cutoff` 是信息截止日（公告日和数据更新日都不得超过它）。
- `alias` 现在是空对象。若某个代码发生迁移，使用者可在自己的配置中补 `{"旧代码": "新代码"}`，但必须保证新代码在 `profiles_supplement.parquet` 中且合并后不再重复计数。公开版不再预置任何真实证券的别名。
- `growth_threshold` 是 `sales_yoy ≥ 阈值` 的“高增”口径（不是 `>`）；`small_sample_n` 是行业样本提示阈值；`financial_sectors` 用于金融行业判定。它们都是方法参数，修改后结果不可与原快照直接比较。
- `qoq_previous` 只声明某个批次用哪个上一批次做同样本环比；缺省没有上期时，环比列为空。

### 3.2 季度报表 parquet

`scan.py` 的 `Store.table()` 查找顺序为：

1. `GSI_DATA_DIR/<inputs_dir>/<KIND>_<报告期>.parquet`；
2. `GSI_DATA_DIR/<local_data>/<KIND>_<报告期>.parquet`（当前 `local_data="."`，即数据根目录）；
3. 仅当本地和 `inputs` 都没有该文件时才读 `GSI_OUTPUT_DIR/cache/eastmoney/<snapshot>/<KIND>_<报告期>.parquet` 的补数；若本地文件存在，同一文件内已有的代码优先，补数只追加本地没有的代码。

文件名：`GINCOME_<YYYY-MM-DD>.parquet`、`GCASHFLOW_<YYYY-MM-DD>.parquet`。当前两批配置需要：

- 利润表：`2025-03-31`、`2025-06-30`、`2025-09-30`、`2026-03-31`、`2026-06-30`、`2026-09-30`；
- 现金流量表：`2025-06-30`、`2025-09-30`、`2026-06-30`、`2026-09-30`。

所需字段：

| 表 | 必需字段 | 口径 |
|---|---|---|
| `GINCOME` | `SECUCODE`、`REPORT_DATE`、`NOTICE_DATE`、`UPDATE_DATE`、`ORG_TYPE`、`TOTAL_OPERATE_INCOME`、`OPERATE_COST`、`PARENT_NETPROFIT`、`DEDUCT_PARENT_NETPROFIT`；可选 `SECURITY_NAME_ABBR` | 利润表累计数。`SECUCODE` 形如 `000001.SZ`/`600000.SH`/`920xxx.BJ`；前 6 位为代码；`REPORT_DATE` 必须等于文件名对应日期；金额单位元。`NOTICE_DATE` 是公告日，`UPDATE_DATE` 是数据商更新日。 |
| `GCASHFLOW` | `SECUCODE`、`REPORT_DATE`、`NOTICE_DATE`、`UPDATE_DATE`、`NETCASH_OPERATE` | 现金流量表累计数；`NETCASH_OPERATE` 为年初至报告期累计经营净现金流，单位元。 |
| 兼容列（若保留会被读入） | `SECURITY_TYPE_CODE`、`OPERATE_PROFIT`、`INVEST_INCOME`、`CONSTRUCT_LONG_ASSET`、`SALES_SERVICES` 等 | 当前聚合不需要；采集脚本会请求其中部分字段。 |

数据质量约定：

- `REPORT_DATE` 异常会被 `Store.table()` 拒绝；同一 `<KIND>_<DATE>` 文件内代码必须唯一；代码统一补足 6 位。
- 缺失的字段值保持 `NaN`，绝不能填成 0；`NOTICE_DATE`/`UPDATE_DATE` 会转换为日期，缺失保留 `NaT`。
- 同一批使用的四期利润表和两期现金流量表中，任一 `NOTICE_DATE > cutoff` 或任一 `UPDATE_DATE > cutoff` 的公司会被标为不可比，不进入行业聚合（但仍在 `公司.csv`，并保留参考数值和原因）。
- 数据是快照的**最新版本**，不是严格的历史时点数据库。`UPDATE_DATE` 可能是数据商后来统一刷新的；这只能标记修订风险，不能证明或还原当时版本。使用最新快照时，务必在结论中保留此限制。

### 3.3 参考表与补充缓存

| 文件（相对输出根目录） | 必需字段 | 用途 |
|---|---|---|
| `cache/master.parquet` | `code`、`name`、`sector`、`csrc` | 沪深证券主表；`code` 是 6 位字符串。`sector` 是 EM2016 二级行业（与 `profiles.em2016` 同级），`csrc` 可用于金融业判断（`csrc` 以“金融业”开头）。 |
| `cache/meta.parquet` | `code`、`last`、`ipo` | 证券最后交易日和上市日；`last ≥ cutoff` 且 `ipo ≤ cutoff` 才进入沪深候选池。`last` 是近似“截止日在市”依据，不是退市证明。 |
| `cache/eastmoney/<snapshot>/profiles_supplement.parquet` | `code`、`SECURITY_NAME_ABBR`、`em2016`、`EM2016`、`list_date` | 补全名称、EM2016 二级行业和上市日；北交所入池和 `alias` 目标也需要此表。`fetch_profiles.py` 会同时写 `EM2016` 和从其中取第二段的 `em2016`。**两列都要保留且为字符串列**：`build_universe()` 即使 `em2016` 已有值，也会先求值 `profiles.get("EM2016", …).str.split("-").str[1]` 作为回退；缺 `EM2016` 列会在进入计算前报 `Can only use .str accessor with string values`。 |
| `cache/eastmoney/<snapshot>/bse_list.parquet` | `code`、`name`，建议有 `list_date` | 北交所证券清单；仅 `920xxx` 进入候选，上市日按 `profiles_supplement.list_date`（缺失时回退清单列）决定。 |
| `cache/eastmoney/<snapshot>/GINCOME_*.parquet`、`GCASHFLOW_*.parquet` | 同 3.2 | 可选公开接口补数；只用于本地和 `inputs` 都缺失的代码；不能替代本地完整快照。 |

注意两处容易误用的地方：

1. **当前代码读取 `cache/master.parquet`、`cache/meta.parquet` 和 `cache/eastmoney/<snapshot>/{profiles_supplement,bse_list}.parquet` 是强依赖**，即使某季全部公司都在本地报表中也必须准备这些参考文件；否则会在入池阶段失败。它们是参考快照，不是可由 `scan.py` 单独生成的文件。
2. 原采集脚本链条中 `fetch_extra.py` 写出的是 `universe.parquet`，而 `fetch_profiles.py` 和 `scan.py` 读取的是同目录的 `bse_list.parquet`；公开版为保持原计算逻辑和采集代码，未擅自重命名或改写这个对应关系。若要使用可选补数流程，请按上述字段准备/转换 `bse_list.parquet`（至少 `code,name`），或自行提供 `profiles_supplement.parquet` 后直接离线运行扫描。这个采集链条的不一致属于已知的人工准备项，不影响纯离线扫描。

北交所筛选只认 `920xxx` 当前代码，排除其他板块的旧代码和“定转”等非股票代码；不要按名称中含“退”等字样自行删除公司，缺数不等于退市。行业只使用 EM2016 二级分类，不使用异质粒度标签（如 `f100`）。

### 3.4 数据来源与合规

仓库不附带、不分发上述任何数据。`fetch_extra.py`、`fetch_profiles.py` 中的接口只是**公开数据来源示例**（东方财富数据中心/行情接口），使用者需要：

- 自行确认接口、字段、时间范围和数据使用条款；
- 遵守访问频率、Robots/服务条款和当地法律，不绕过登录、验证码、鉴权或反爬；
- 对拿到的数据做报告期、唯一代码、公告日、修订日和字段完整性校验；
- 清楚第三方公开接口返回的是当前最新值，不等于信号截面当日的历史版本。

没有网络或没有数据时，不要运行采集脚本；离线扫描只读本地文件。

## 4. 输出

运行 `python scan.py run` 后，在 `GSI_OUTPUT_DIR/<batch>/` 下生成四个文件：`公司.csv`、`行业.csv`、`说明.md`、`manifest.json`。CSV 使用 UTF-8 BOM，缺失值为空；6 位代码以引号保留前导零。

### 4.1 `公司.csv`

必需列按顺序为：`code,name,sector,notice,sales_yoy,profit_better,gross_delta,core,revenue,cash_better,status`。

| 列 | 定义 |
|---|---|
| `code` | 6 位证券代码，北交所当前代码为 `920xxx` |
| `name` | 证券简称；主表缺失时用报表里的简称或 F10 资料补全，仍空则留空（`verify` 会报错：正常完整快照不应有空名） |
| `sector` | 最新 EM2016 二级行业快照，不是历史时点分类 |
| `notice` | 本报告期利润表的 `NOTICE_DATE`；无本期报告为空白 |
| `sales_yoy` | **单季**营业总收入同比，小数；本期单季及上年同季单季均由累计值差分，分母必须 > 0，否则空白 |
| `profit_better` | 本期单季扣非归母净利润 > 0 且 > 上年同季同口径金额则 1（含盈利增长与扭亏为盈），否则 0；缺数空白。仍处于亏损的微幅减亏另记在 `loss_narrowed`，不计入 `profit_better` |
| `gross_delta` | 单季毛利率 − 上年同季单季毛利率，小数差（0.02 即 +2 个百分点）；金融报表不适用，缺营业成本/营收非正时空白 |
| `core` | 本期单季扣非归母净利润，亿元 |
| `revenue` | 本期单季营业总收入，亿元 |
| `cash_better` | 本期**单季**经营净现金流 > 上年同季单季则 1，否则 0；缺任一期现金流差分输入则空白 |
| `status` | 等于 `可比` 才进入行业聚合；否则为原因说明（如公告晚于截止日、截止日后更新、报告期末后上市(新股)、单季营收/扣非缺数、同期单季营收≤0、单季营收≤0、未披露报告、公告日期缺失），多个原因用 `；` 连接 |

附加列：

| 列 | 定义 |
|---|---|
| `market` | 沪市主板 / 深市主板 / 创业板 / 科创板 / 北交所（按代码前缀识别） |
| `org_type` | 本期利润表 `ORG_TYPE`，缺失时回退其他使用期，仍缺为空 |
| `financial` | 1=非通用报表类型，或行业在 `financial_sectors` 中，或 `csrc` 以“金融业”开头；否则 0 |
| `gross_applicable` | 1=非金融且两期单季营收、营业成本齐全且两期单季营收均 > 0，可用于毛利率；否则 0 |
| `gross_status` | `适用` / `金融不适用` / `缺营业成本` / `营收非正` |
| `revenue_prev`、`core_prev` | 上年同季单季营收、单季扣非归母净利润，亿元 |
| `profit_delta` | 单季扣非金额同比变动（本年同季 − 上年同季），亿元 |
| `loss_narrowed` | 1=本期单季扣非仍 ≤ 0 但高于上年同季（亏损收窄），否则 0；用于与正盈利改善区分 |
| `gross`、`gross_prev` | 本期、上年同季单季毛利率（小数） |
| `cash_q`、`cash_q_prev`、`cash_delta` | 本期单季经营净现金流、上年同季单季、单季差额，亿元 |
| `cash_ytd`、`cash_ytd_prev` | 本期与上年同期年初至今累计经营净现金流（审计参考），亿元 |
| `both_better` | 1= `sales_yoy ≥ 0.15` 且 `profit_better = 1`；否则 0；缺数空白。行业 `both_share` 的分子口径 |
| `notice_max` | 本批所有使用的利润表与现金流量表各期 `NOTICE_DATE` 最大值 |
| `updated_max` | 本批所有使用报表 `UPDATE_DATE` 最大值 |
| `notice_late` | 1=任一使用报表公告晚于截止日；0 否则 |
| `updated_after_cutoff` | 1=任一使用报表的 `UPDATE_DATE > cutoff`（修订风险）；0 否则 |
| `cash_available` | 1=两期单季经营现金流均可计算；0 否则 |
| `list_date` | 上市日期：沪深取 `meta.ipo`，北交所取 F10 上市日；缺失留空 |
| `listed_by_report_end` | 1=上市日 ≤ 报告期末；0=报告期末之后才上市（主口径已标为不可比并剔除行业分母） |
| `data_source` | 本行使用的输入来源组合：`local`（含 `inputs` 本地覆盖可能显示为 local/inputs 的实际实现标记）、`api` 等；精确字符串由 `Store.table()` 内部 `_src` 决定（`inputs` / `local` / `api`），多个来源以 `+` 连接 |
| `missing_inputs` | 缺失的输入报表清单，如 `利润表2026-03-31;现金流量表2026-06-30` |
| `notes` | 可比公司的补充提示（如现金流缺数、毛利率不适用），不改变 `status` |

### 4.2 `行业.csv`

必需列按顺序为：`sector,n,sales_median,growth_share,profit_share,gross_share,both_share,cash_share`。

| 列 | 定义 |
|---|---|
| `sector` | EM2016 二级行业 |
| `n` | 该行业 `status=可比` 的公司数；是 `sales_median`、`growth_share`、`profit_share`、`both_share` 的分母（后三者缺数时按各自可用数，见实现） |
| `sales_median` | 可比公司 `sales_yoy` 中位数，小数 |
| `growth_share` | `sales_yoy ≥ 0.15` 的可比公司数 / 可计算 `sales_yoy` 的样本数（可比行要求该值存在，因此正常等于 `n`） |
| `profit_share` | `profit_better = 1` 的公司数 / 可计算 `profit_better` 的样本数 |
| `gross_share` | 可比公司中 `gross_delta > 0` 的公司数 / `gross_n`；金融行业为空 |
| `both_share` | `sales_yoy ≥ 0.15` 且 `profit_better = 1` 的公司数 / `n` |
| `cash_share` | `cash_better = 1` 的公司数 / `cash_n` |

附加列：

| 列 | 定义 |
|---|---|
| `gross_n` | `gross_applicable = 1` 且 `gross_delta` 可计算的样本数；是 `gross_share` 的分母 |
| `cash_n` | `cash_better` 可计算的样本数；是 `cash_share` 的分母 |
| `n_universe` | 该行业候选公司数（含不可比） |
| `coverage` | `n / n_universe` |
| `financial_n` | 该行业中 `financial=1` 的公司数 |
| `is_financial_sector` | 1=金融行业（与非金融分榜排名），否则 0 |
| `small_sample` | `n < small_sample_n`（缺省 10）时为 1，否则 0 |
| `breadth_score` | 可用正交分量的简单算术平均：`growth_share`、`profit_share` 总在；若 `gross_n > 0` 加 `gross_share`，若 `cash_n > 0` 加 `cash_share`（不再重复计入 `both_share`）。 |
| `breadth_rank` | 仅非金融且 `n ≥ small_sample_n` 的行业按 `breadth_score` 降序、`n` 降序参与排名，从 1 开始；金融或样本不足为空白。 |
| `fin_breadth_rank` | 仅金融且 `n ≥ small_sample_n` 的行业单独按 `breadth_score` 降序、`n` 降序排名，不与非金融混排。 |

- 行业表按 `small_sample`（0 在前）、`breadth_score` 降序、`n` 降序、`sector` 排序。
- 当 `qoq_previous` 配置了相邻上期且上期输出存在时，行业表还追加同样本环比列：`same_n`、`q2_same_sales_median`、`q2_same_growth_share`、`q2_same_profit_share`、`q2_same_gross_share`、`q2_same_both_share`、`q2_same_cash_share`、`d_sales_median`、`d_growth_share`、`d_profit_share`、`d_gross_share`、`d_both_share`、`d_cash_share`、`qoq_note`。`same_n` 是两期都 `status=可比` 且在同一行业的交集公司数；`q2_same_*` 是这些公司在上一期的指标；`d_* = 本期同样本指标 − 上期同样本指标`。`same_n < small_sample_n` 标“样本小(n=…)，仅提示”，`same_n < 3 × small_sample_n` 标“样本较小(n=…)，谨慎”，更小样本不能当行业结论。没有相邻上期输出时这些列为空并在 `qoq_note` 写明未做环比。
- 行业只输出当期有至少一家可比公司的行业；没有可比样本的候选行业不出现。
- `说明.md` 是程序按本批实际数据自动生成的批次说明，**不是本仓库附带的结论**；`manifest.json` 记录输入/输出哈希、代码和配置指纹、覆盖统计、生成时间与口径提示。它不包含任何预先嵌入的排名。

### 4.3 `manifest.json`

包括：`batch`、`report_date`、`cutoff`、`generated_at`、`code_version`、`code_sha256`、`config_sha256`、`fingerprint`、`inputs`（实际读入的输入文件路径、字节数、SHA-256）、`outputs`（`公司.csv`、`行业.csv`、`说明.md` 的哈希/字节数）、`stats`（候选池数、可比数、北交所/主板数量、覆盖率、公告晚/更新晚数量、金融数等）和口径提示。后续运行以指纹判断输入、配置或代码是否改变；改变了且已有输出时默认拒绝覆盖，避免静默漂移。

## 5. 运行命令

在 `config.json` 所在目录或其外均可运行（路径默认相对脚本位置；环境变量相对调用时当前目录）：

```powershell
# 帮助与配置（离线，不写文件）
python scan.py --help
python scan.py run --help
python scan.py verify --help

# 主扫描：运行 config.json 中全部批次
python scan.py run

# 只跑某个批次
python scan.py run --quarters 2026Q3

# 输入、配置或代码指纹变了，确认后用 --replace；旧批次归档到 _archive/<batch>__<时间>/
python scan.py run --replace

# 校验已生成批次的字段、BOM、可比数量、行业 n 合计和 manifest 哈希
python scan.py verify

# 指定另一份配置
python scan.py --config .\my-config.json run
```

可选联网补数（仅在你确认数据源条款、已有合法输入且需要补数时）：

```powershell
python fetch_extra.py --fetch-date 2026-12-21
python fetch_profiles.py --fetch-date 2026-12-21
```

补数会把结果写到 `GSI_OUTPUT_DIR/cache/eastmoney/<fetch-date>/...`；`scan.py` 只读取配置 `snapshot` 对应的目录，因此要让 `--fetch-date` 与 `config.json` 的 `snapshot` 相同（或事后把目录放到对应标签下）。`fetch_profiles.py` 需同目录已有 `bse_list.parquet`，见 3.3 的已知准备项。离线扫描不会自动调用这两个脚本。

新增报告期或手工增量：

1. 把该季度及基期所需的完整 `GINCOME_<date>.parquet`、`GCASHFLOW_<date>.parquet` 放入 `GSI_DATA_DIR/inputs/`；`inputs` 中的同名文件优先于本地与补数缓存，并被视为该报告期的完整快照（不与本地混合）。
2. 在 `config.json` 的 `batches` 增加批次（`report_date`、`cutoff`），必要时设置 `qoq_previous`；`batch_dates()` 会自动推导以前季度和上年同期日期。
3. 同步更新 `master`/`meta`/北交所参考表或 `snapshot` 指向的补数缓存，否则“全市场”的证券池仍是旧快照。首次新批次无需 `--replace`；字段或阈值修改会造成指纹变化，旧批次需确认后再覆盖。

## 6. 计算方法摘要

### 6.1 入池与截止日

- **沪深**：`master` 中 `meta.last ≥ cutoff` 且 `meta.ipo ≤ cutoff` 的代码；`last` 是截至快照末最后交易日的近似，不用“今天是否仍在市”回删历史。
- **北交所**：`bse_list` 中代码以 `920` 开头且上市日 ≤ `cutoff` 的证券；排除旧代码/非股票代码，不按简称含“退”等字样删行。北交所缺失报告仍进入候选并标不可比。
- 名称和行业补全：`master` 缺失名称时优先用 `profiles_supplement.SECURITY_NAME_ABBR` 和补数利润表里的简称；行业缺失或“未分类”时只用同一级 EM2016 二级行业补，不用更粗/更细的 `f100` 等字段。补不上的保持“未分类”或空名，由 `verify` 暴露。
- `alias` 是可选的代码迁移映射，旧代码和新代码只保留新代码一次；必须在 `profiles_supplement` 有目标代码。当前公开配置为空，不预置任何公司。
- 候选池按信息截止日已上市留档，但报告期末之后才上市的新股（`listed_by_report_end=0`）在主口径中标记 `status="报告期末后上市(新股)"`，自动剔除出行业可比分母，避免将上市前招股书追溯报表混入常规定期报告分母。

### 6.2 单季与同比

- 输入为年内累计数。单季值：Q1 直接取一季累计；Q2 = 中报累计 − Q1 累计；Q3 = 前三季累计 − 中报累计；Q4 = 年报累计 − 前三季累计（`batch_dates()` 同时给出上年同期和上年同期期初日期用于同比）。
- `sales_yoy = 本期单季营收 / 上年同季单季营收 − 1`，分母必须 > 0；本期或上年同期单季营收 ≤ 0 或缺数时标不可比/留空，不做零值填补。
- `profit_better` 要求单季扣非归母净利润 > 0 且高于上年同季（覆盖盈利增长与扭亏为盈）；仍为负值的亏损收窄单独标在 `loss_narrowed=1`，不混入 `profit_better` 与 `both_better`。
- `gross_delta` = 本期单季毛利率 − 上年同季单季毛利率，毛利率 =（单季营收 − 单季营业成本）/ 单季营收；仅非金融报表且两期营收与成本齐全、两期营收均 > 0 时适用。
- `cash_better` 比较本期单季经营净现金流与上年同季单季（由累计现金流差分得到，与营收/扣非/毛利口径对齐）。毛利率或现金流缺数不改变 `status=可比`，但会让对应 share 的分母变小，并在 `gross_n`、`cash_n`、`notes` 中显示。
- 主可比口径 `status=可比`：本期利润表存在；本期及基期所需的利润表期数齐全；单季营收、单季扣非金额均可算且两期单季营收 > 0；公告日全部 ≤ cutoff；任一使用输入 `UPDATE_DATE` 不晚于 cutoff；用到的 `NOTICE_DATE` 不缺。金融报表仅影响毛利率，不影响收入/扣非/现金流聚合。其他原因全部写进 `status`，缺数不当作 0。

### 6.3 行业聚合与排序

- 仅 `status=可比` 的公司进入行业聚合；所有可比公司按其 `sector` 分组；每个有可比样本的行业计算 `n`、`sales_median`、`growth_share`、`profit_share`、`both_share`、`gross_share`、`cash_share`、`breadth_score` 等。
- 高增门槛由 `growth_threshold` 控制（缺省 0.15）；`both_better` 是 `sales_yoy ≥ 0.15` 与 `profit_better=1` 的交集。
- `small_sample_n` 缺省 10；`n < 10` 标 1 并排在后面，不参与 `breadth_rank`；它只用于提示样本量，不是统计显著性检验。`breadth_score` 只用于同批排序和横向查看，不是收益预测，也没有做行业中性、估值或其他风险调整。
- 同样本环比只用两期都在各自文件里 `status=可比` 且 `same_n` 完整的交集；`same_n < 10` 的提示样本小，不能独立当成行业改善证据。上期结果不是当前数据的一部分，而是相邻批次的输出文件；换了数据版本要同时重跑相邻批次。
- 主口径同时采用“最新公告/更新日可见”的门槛：公告晚于 cutoff 或 `UPDATE_DATE > cutoff` 都被剔出可比。数据商对历史报表的更新、同一日期批量刷新、公告日缺失、基期缺数和负营收是主要不可比来源；真实使用时需要逐行看 `status`、`missing_inputs`、`notes` 和 `data_source`，不能只看行业均值。

### 6.4 版本保护与可复现

- 指纹 = `scan.py` 的 SHA-256 + 配置文本的 SHA-256 + 所有实际读入文件（`master`、`meta`、`profiles_supplement`、`bse_list`、所用 `GINCOME`/`GCASHFLOW`）的路径/字节数/SHA-256 + 批次元数据。
- 同一指纹且四个输出存在时直接跳过；输出缺失会重写；指纹不同且目标批次已有内容时，除非 `--replace` 否则明确 `REFUSE`。`--replace` 先把旧批次移到 `_archive/` 再写新目录，不静默覆盖。
- 写批次时先在 `_staging_*` 组装并计算输出哈希，再原子替换到目标；`verify` 重新校验字段、BOM、代码格式、状态计数、行业 `n` 合计、必需值缺失、净利率/收入正值等不变量，以及 manifest 中的输出哈希。校验不替代数据源质量核查。

## 7. 测试与已知限制

### 7.1 公开版的离线验证

- `python -m py_compile scan.py fetch_extra.py fetch_profiles.py` 已通过；`python scan.py --help`、`python fetch_extra.py --help`、`python fetch_profiles.py --help` 均可离线显示帮助（不需要任何数据）。
- 在没有数据的空临时数据目录下可加载配置并解析 `DATA_ROOT`、`OUTPUT_ROOT`、`Store.cache`、`Store.inputs`、`Store.local_data`，验证两个路径环境变量生效；没有运行 `scan.py run`，因为仓库不含任何报表/参考表数据，也没有下载数据。
- 只要有按照 3.2、3.3 准备的完整输入，即可离线运行；若缺 `master/meta`、`profiles_supplement`/`bse_list` 或所需期间的报表，程序会明确报错（缺文件、缺列、报告日不符、重复代码等），不会用空值代替。
- 用一份自造的极小临时样本（一家可比的主板和一家不可比的北交所公司）做过离线冒烟：在临时目录设置 `GSI_DATA_DIR`/`GSI_OUTPUT_DIR` 后，`run --quarters 2026Q2` 与 `verify` 均通过，输出落在临时目录的 `2026Q2/`，代码目录没有产物。该测试还确认 `profiles_supplement.parquet` 必须带 `EM2016` 字符串列，且至少有一家 `status=可比` 公司；**若整个候选池没有任何可比公司，原实现的 `aggregate_industry()` 在空表上访问 `n` 会报 `KeyError`**，公开版未改变该计算路径，极小样本试跑时请留意。

### 7.2 必须保留的限制

1. **不是收益预测，也不是投资建议。** 本扫描只量度单季财务改善的宽度和行业覆盖，不做估值、股价、流动性、订单兑现、公司治理或会计质量判断；`breadth_score` 高的行业不等于股票收益高。原内部批次说明和优先跟踪判断未随代码公开。
2. **快照不是历史时点库。** 参考表、分类和公司报表是某个日期的交付快照；报表 `UPDATE_DATE` 在快照里可能是后来批量更新，`NOTICE_DATE` 仅精确到日，无法还原当日盘前/盘后、原始披露版本和全部前期基数。被剔为“截止日后更新”只是风险保护，不等于已证实重述；未被标记也不证明没有修订、重述或会计差错。
3. **行业分类不是历史时点分类。** `sector` 是快照日 EM2016 二级行业；历史并购、更名、跨行业重分类会带来前视混淆。`n` 和 `breadth_score` 只描述快照分类下的同报告期公司集合。
4. **单季差分受累计口径与缺数影响。** 累计数缺失、负营收、非标准报表、并表日期变化、重述和币种/单位错误会直接影响单季值和同比；代码不做零填补，不做通胀/季节性调整，也不判断改善是否来自低基数、补贴、投资收益或一次性事项。金融报表的毛利率不适用，`breadth_score` 可比口径因此不一致。
5. **候选池是近似。** `last ≥ cutoff` 是用最后交易日近似仍在市；上市日、名称、行业和代码变更需使用者维护参考表；北交所旧代码和新三板历史口径可能与沪深不完全一致；`bse_list.parquet` 的采集链条存在上一节所述人工准备项。没有把今天仍上市当作历史可得的默认筛选，也不自动补全历史退市证券。
6. **行业小样本和同样本环比不稳定。** `small_sample_n=10` 只是展示门槛，不是显著性；`breadth_rank` 可能随一两家公司或缺数变化，跨期同样本更可能受公司结构变化影响。不要据此构造集中行业组合或交易信号。
7. **数据源示例不构成分发或授权。** 公开接口字段、权限、限流和条款随时间变化；仓库不包含会话凭据、登录令牌、认证信息、缓存或数据。使用者自行获取数据时需独立遵守条款并承担数据质量责任。
8. **公开版与原内部版的差异。** 已去掉全部本机路径和内部相对路径引用，改用 `GSI_DATA_DIR`/`GSI_OUTPUT_DIR`；清空了预置代码别名（`config.json` 的 `alias` 为空，可在自己的配置添加）；删除原文档与内部行业结论；保留计算逻辑、阈值、样本提示和版本保护。源内部版的 `扫描说明.md` 中有基于当时数据的行业摘要和优先跟踪判断，**本公开目录刻意不复制**，本 README 也不改写、不引用那些结论。
