# 📄 来也 ADP CLI 与智能体文档处理 Skill

[English](README.md) · **简体中文**

## 🌟 什么是ADP？
来也ADP（全称：Laiye Agentic Document Processing） 是来也科技面向智能体时代打造的智能体原生文档处理平台，为企业提供全链路文档处理一体化解决方案。

平台提供文档解析、信息抽取、文种分类、原文回标及系统集成能力，包含开箱即用应用与自定义字段配置，可处理票据、订单、卡证、合同和报告等企业文档，满足标准化录入、资料整理和专属字段抽取等业务需求。

借助本 Skill，你可以通过自然语言让 AI 助手使用 ADP CLI 完成文档解析、信息抽取和批量整理。只需提供文件并说明需求，例如“提取这些发票的号码、日期和金额，汇总成表格”。

本仓库同时维护 CLI 程序、智能体入口 `SKILL.md` 和 CLI 内置使用指南，但 CLI 与外层 Skill 独立分发、独立安装。CLI 通过正式 npm 包安装；Skill 可以单独添加到支持终端执行和文件读取的智能体平台，不需要携带 CLI 程序。具体命令、预制应用、区域差异和处理限制随 CLI 安装，由 `adp skills` 返回的内置指南维护。下文介绍 ADP 平台的业务场景；平台界面中的配置、人机协同等能力不表示 CLI 均已开放。

## 🗂️ 使用场景与适合人群

从单张票据的信息录入，到多份材料的分类与整理，ADP 提供对应的解析、抽取和分类能力。通过 Skill 处理时，按 CLI 支持的能力和实际返回整理结果：

| 使用场景 | 适合人群 | ADP 可以帮助你完成什么 |
| --- | --- | --- |
| **财务应付材料整理** | 应付会计、财务业务专员、财务共享中心审核人员 | 解析付款申请、合同、发票及入库或验收材料，抽取主体、金额、数量与付款依据，保留来源，便于后续核对。 |
| **差旅与日常费用票据整理** | 费用会计、差旅审批人、报销对接人员 | 抽取车票、餐饮及住宿票据的日期、金额等信息，对支持验真的发票执行核验，供后续报销核对使用。 |
| **供应商与被投企业财报处理** | 金融风控分析师、供应链金融审核人员、集团财务分析人员、行业研究员 | 解析财报全文与表格，按用户指定字段整理公司、年度及报表信息，保留各项数据来源，减少长篇财报的人工摘录。 |
| **海外发票与收据处理** | 跨境电商财务与运营团队、跨国企业应付会计、国际采购团队 | 处理不同语言、币种与版式的海外发票、收据和小票，将分散的票据信息转为结构化字段，供应付、报销和财务系统使用。 |
| **国内票据抽取与验真** | 企业财务人员、费用会计、税务合规人员、共享中心审核人员 | 识别增值税发票、火车票、机票行程单等常见财务票据，提取票面信息，并对支持验真的发票执行核验，减少逐张录入与查验。 |
| **采购订单录入** | 供应链采购人员、应付会计、供应商管理人员、采购共享中心 | 提取采购订单的买卖双方、商品明细、数量、价格及交货条款，输出结构化数据，便于接入 ERP，并为后续收货单、发票匹配提供数据。 |
| **身份与资质信息采集** | HR 入职管理人员、企业资质审核人员、金融尽调人员、车辆登记与保险业务人员 | 对身份证、营业执照、护照及车辆证照等材料进行类型识别与字段抽取，用于入职材料录入、企业资质整理和车辆信息登记。 |
| **全文解析与知识资料整理** | 负责合同归档、报告整理、知识库建设的人员 | 将合同、报告、手册、论文等文档转为结构化内容，提取全文文本与表格，便于后续存储、检索和分析。 |
| **企业专属文档与组合材料处理** | 负责非标准表单录入、合同信息整理、多单据核对的业务人员 | 自定义抽取字段与分类类别，处理预置应用未覆盖的文档，定位混合材料的原始页码，按企业所需字段整理结果。 |

## ✨ ADP核心优势

- **📦 预置应用快速使用**：提供票据、订单、卡证等抽取应用，复用已有字段配置，减少从零配置的工作。
- **🔎 多单据结果整理**：分别解析或抽取付款申请、合同、发票、入库单等材料，保留关键字段及来源，便于汇总与核对。
- **🛠️ 按企业需求灵活配置**：支持自定义抽取字段、类型、提示词、输出格式与分类类别，适配专属单据和差异化数据需求。
- **📍 结果可追溯、异常可复核**：通过原文回标定位抽取字段与审核异常，结合人机协同将需要关注的材料交由人工复核，便于核对与留痕。
- **🔗 结构化结果衔接业务系统**：将文档内容转为可复用的数据，通过 API 对接 OA、ERP 等系统，减少处理结果的二次录入。
- **💬 在 AI 对话中完成文档任务**：借助 Skill 用自然语言表达目标，让 AI 助手按流程组织应用选择、文件处理和结果整理，方便复用成熟的文档处理方式。

## 🧭 命令总览

直接运行 `adp` 或 `adp --help` 查看顶层命令。以下为本仓库新版 CLI 的中国区中文帮助，可用命令随安装版本和区域变化，以实际输出为准。

```text
用法: adp [选项] COMMAND ...

来也 ADP 文档处理。使用 adp skills show 阅读业务指南。

命令:
  文档处理
    parse           读取全文或指定页的正文、表格和版面结构。
    extract         提取字段值，可使用已有抽取应用或临时指定字段。
    classify        按分类应用识别文档类型，返回各份材料的原始页码和未分类页。
    verify-invoice  使用票面要素查验中国大陆发票。
  应用与集成
    apps            查找和查看应用，创建抽取或分类应用，维护抽取配置。
    webhook         管理 Webhook 订阅和投递日志。
  账号与连接
    config          查看生效配置、保存连接设置或检查连接。省略子命令时显示配置。
    credit          查询当前账号在所连区域的积分余额。
  指南与 CLI 管理
    skills          查看内置指南位置，或用 skills show 阅读业务主题。
    schema          输出本版本、当前区域可用命令和参数的 JSON。
    help            查看某个命令的帮助，如 help parse query。
    version         查看 CLI 版本。
    update          查询可用更新或执行升级。
    feedback        提交使用问题或建议。

输出:
  --json            将一个 JSON 回执写入标准输出。

帮助:
  -h, --help        显示帮助并退出。
  --version         显示 CLI 版本。
```

使用 `adp <命令> --help` 查看具体参数，例如 `adp parse --help`、`adp apps --help`。

## 🚀 快速开始

### 📁 仓库源码结构

```text
adp-cli/
├── README.md          # 英文安装与使用说明
├── README_CN.md       # 中文安装与使用说明
├── SKILL.md           # 智能体入口：加载 CLI 指南并组织任务
├── LICENSE            # 商业许可协议
├── package.json       # npm 包信息和 adp 命令入口
├── bin/adp.cjs        # CLI 启动器
├── adp_cli/           # CLI 程序
├── skills/adp-cli/    # 随 CLI 安装的指南与详细参考
└── tests/             # CLI 测试
```

上面是维护仓库的完整结构，不是分发 Skill 时必须携带的内容。外层 Skill 负责理解目标和组织处理；具体命令、参数、预制应用和任务规则随 CLI 安装，通过 `adp skills` 定位。Skill 不依赖自身目录中存在 `package.json`、`bin/` 或 `skills/`。

### 第一步：安装 CLI

#### 使用 npm 正式包

准备好 Node.js 和 npm，然后执行：

```sh
npm install -g @laiye-adp/agentic-doc-parse-and-extract-cli
adp version
adp --help
```

该命令安装 npm 的 `latest` 正式版。已使用新版 CLI 时，按下文通过 `adp update` 检查和升级，避免用旧的正式包覆盖较新的预览版本。

> 当前发布状态：npm 正式版为 `1.11.0`，本仓库版本为 `2.0.0-beta.1`，尚未发布到 npm。正式版暂不支持本页下述的 `adp skills`、`adp apps` 及新版参数和命令示例。使用本 Skill 前，需要先发布包含这些能力的正式 CLI 包，再通过上面的 npm 命令安装或升级；仅添加 Skill 不会补齐 CLI 中缺少的命令。

`adp skills` 无需 API Key。它的第一行是内置指南的绝对目录；在执行 CLI 的同一环境打开其中的 `README.md`，再按任务读取参考文件。

### 检查与更新 CLI（新版 CLI）

```sh
adp update --check
adp update
adp version
```

`--check` 只检查可用更新；不带该选项时，才会安装检测到的新版本。没有更高版本时保留当前安装，不会因为 npm 上的版本较旧而降级。

- 正式版本检查 `latest`；beta 版本同时检查 `beta` 和 `latest`，按版本顺序选择更新。例如，`2.0.0-beta.1` 可以升级到正式的 `2.0.0`，不会退回 `1.11.0`。升级到正式版后，后续只检查正式渠道。
- 全局 npm 包安装和已注册为当前全局 CLI 的仓库链接均支持升级。仓库链接升级后，`adp` 会切换到已发布的 npm 包，原仓库文件和账号配置保留。
- 仅直接运行源码、未注册为当前 npm 全局 CLI 的版本不执行全局升级，避免更新到另一份安装。按提示完成全局安装后再更新。
- 需要指定已发布版本时，使用 `adp update --version VERSION`；不能指定低于当前版本的版本。

更新检查和安装不需要 API Key，也不会重新配置已有账号。

### 第二步：配置账号连接（新版 CLI）

在账号所属区域获取 API Key：

- [国内版 API Key](https://adp.laiye.com/?utm_source=github&from=getkey)
- [海外版 API Key](https://adp-global.laiye.com/?utm_source=github&from=getkey)

然后在终端执行以下命令，按提示输入 Key。输入内容不会回显：

```sh
adp config set
adp config --json
```

`adp config` 默认显示当前生效配置，等同 `adp config get`；添加 `--json` 可读取结构化结果，服务地址字段统一为 `api_base_url`。

已有 CLI 凭证可直接复用；自动化环境也可在宿主的安全配置中设置 `ADP_API_KEY`，其优先于已保存的 Key。不要把 Key 发到对话、提交到仓库或附在反馈中。

区域、服务地址、租户和语言统一用 `config set` 保存，后续业务命令直接使用已保存设置。以下示例分别用于选择公共云区域和配置专属部署：

```sh
adp config set --region cn --lang zh
adp config set --api-base-url https://adp.example.com --region cn --tenant laiye --lang zh
```

海外公共云使用 `adp config set --region global --lang en`。只修改这些设置时，无需再次输入已有 Key。未指定公有云地址时，CLI 会判断 Key 所属区域；不按会话语言选择区域。自动化环境仍可用 `ADP_REGION`、`ADP_API_BASE_URL`、`ADP_TENANT_NAME` 和 `ADP_LANG` 覆盖已保存的对应设置。业务命令、`schema`、`help` 和 `skills` 不接受 `--region`、`--api-base-url`、`--tenant`、`--lang`。

需要排查连接或授权问题时，再运行：

```sh
adp config check --json
```

`config check` 会联网检查连接和授权，不提交文档处理任务，也不是每次处理文件的固定前置步骤。

### 第三步：添加 Skill

将 [SKILL.md](SKILL.md) 按宿主的要求放入独立的 Skill 目录并添加到智能体平台，无需一并复制 CLI 源码或内置指南。宿主需要能执行终端命令、读取本地文件，并访问通过 npm 安装的 CLI。仅安装 npm 包不会自动把 Skill 注册到智能体平台。

准备好文件后，直接说明目标：

> 帮我提取这些发票的号码、日期和金额，并汇总成表格，保留来源文件名。

AI 助手会先用 `adp skills` 读取与 CLI 配套的指南，再选择命令并整理实际返回结果。只使用终端时，无需添加 Skill。

### 第四步：直接调用示例（新版 CLI）

用实际文件路径替换示例文件。路径包含空格时加双引号；文件在当前终端所在的机器或容器中必须可读。本地文件会由 CLI 上传，也可直接传入可访问的 HTTP(S) 文件地址。

```sh
adp parse ./contract.pdf --json
adp extract ./invoice.pdf --app overseas-invoice --json
```

也可沿用按输入方式组织的子命令。`local` 接收本地文件或目录；`url` 接收文件地址或每行一个 URL 的 UTF-8 清单。使用 `--input-list -` 可从标准输入读取文件清单。

```sh
adp parse local ./contract.pdf --json
adp extract url ./invoice-urls.txt --app overseas-invoice --json
```

任务操作放在对应的业务组下。`adp parse query`、`adp extract query` 和 `adp classify query` 查询各自的任务，添加 `--watch` 持续等待；`cancel` 取消尚未被领取的文档任务。

需要自定义字段时，先创建 UTF-8 编码的 `fields.json`：

```json
[
  {"name": "合同编号"},
  {"name": "合同金额", "prompt": "返回含税总金额"}
]
```

然后执行：

```sh
adp extract ./contract.pdf --fields-file ./fields.json --json
```

一次性字段抽取支持 1–20 个不同名称的字段，同步返回结果。每次抽取须选择已有应用或提供本次字段列表。解析默认使用增强解析 2.0（fast_vlm），关闭来源坐标、去除页眉页脚和印章识别；需要时分别传入 `--highlight`、`--remove-header-footer` 或 `--recognize-stamps` 开启。每个开关只使用一个名称：直接传入表示开启，也可写成 `--highlight=true`；写成 `--highlight=false` 表示关闭。抽取的翻译、坐标、置信度和验真开关未传入时沿用应用配置；支持多票拆分的海外票据应用默认开启拆分，可用 `--multi-ticket=false` 关闭本次拆分；额外逐页识别结果默认不附带，适用范围见抽取指南。

同步请求默认 300 秒；解析和抽取可用 `--timeout` 在 1–900 秒内调整。普通解析、按应用抽取和分类默认同步；仅对支持异步的命令使用 `--async` 或 `--no-wait`。异步轮询及查询的 `--watch` 默认等待 900 秒，同样使用 `--timeout` 调整，可设置超过 900 秒的轮询时限。

按名称或文种查找可用应用，再按返回的 ID 读取字段配置。需要长期复用时，可创建高速抽取应用或分类应用。配置文件格式见内置应用指南。

```sh
adp apps list --type extract --source custom --name "采购合同" --json
adp apps get APP_ID --json
adp skills show apps
```

批量提交并保存原任务引用，之后继续查询：

```sh
adp extract ./invoices --app overseas-invoice --no-wait --export ./tasks.json
adp extract query --file ./tasks.json --watch --json
```

取消用户指定、尚未被领取的文档任务：

```sh
adp parse cancel TASK_ID --json
```

将 `TASK_ID` 替换为实际 ID；任务已被领取或已结束时不能取消。查询时添加 `--watch` 可持续等待。等待超时后沿用原引用查询，受理状态未知时不要重复提交。

用量以实际返回的已记录积分为准，最终扣费以账单为准；未返回金额时不填零或估算。CLI 多文件处理及多任务查询、取消自动读取账号返回的并发额度，并缓存 24 小时；缓存按 Key、服务地址和租户隔离。刷新失败时沿用同一账号连接的已有有效额度，既无有效返回又无缓存时回退为 `1`。实际并发不超过输入数量和账号额度，无需手动设置。单份输入按 `1` 处理，无需查询额度。账号额度是共享上限，不代表本次 CLI 独享的可用名额，也不代表队列容量。

使用 `--async` 时，每个并发槽提交一份文档并等待该任务结束或等待超时后，才处理下一份。此时 `--timeout` 是每个任务的轮询时限，默认 900 秒，从该任务提交成功后开始计算，不是整批调用的总时限；查询的 `--watch` 也按每个任务分别计时。`--no-wait` 不等待结果，只限制同时提交的请求数，可能将整批任务逐步全部提交，不能据此认定后台未完成任务数不超过该并发值。等待超时或查询错误只结束本地等待，原任务可能仍在处理，应保留原引用继续查询。

所有命令的帮助按参数用途分组。用 `adp parse --help` 查看解析参数，用 `adp config set --help` 查看连接和语言设置。`--json` 控制本次执行的输出方式，仍可用于业务命令；它不属于持久连接配置。

更多命令与预制键由 `adp skills` 返回的已安装 CLI 指南提供，用 `adp skills show extract` 阅读抽取指南，或运行 `adp schema` 获取当前版本在已配置区域的命令、参数和示例。

### 常见安装问题

- **找不到 `adp`**：重新打开终端，并确认 npm 的全局命令目录已加入 `PATH`。可用 `npm prefix -g` 查看安装前缀；Windows 的命令通常在此前缀下，macOS / Linux 通常在其 `bin` 子目录下。
- **PowerShell 提示脚本执行受限**：可将安装命令中的 `npm` 换成 `npm.cmd`，将 `adp` 换成 `adp.cmd`。
- **提示 `PYTHON_UNAVAILABLE`**：若所安装的 CLI 提示此错误，按提示准备 Python 3.10+ 并加入 `PATH`，或用 `ADP_PYTHON` 指定 Python 可执行文件的完整路径；变量值只写可执行文件路径，不带启动参数。
- **提示不认识 `skills` 或 `apps`**：先运行 `adp version` 和 `adp --help`，再用上面的正式 npm 命令升级。最新版仍不支持时，需要发布兼容版本；不要把 CLI 版本差异当成账号权限或服务不可用。
- **正式 npm 包提示不支持当前系统或缺少可执行程序**：当前正式版支持 Windows、macOS、Linux 的 x64 / arm64；安装时不要省略 npm 可选依赖。

## 💬 支持与联系我们

- 📖 **产品操作手册**：[ADP 公有云操作手册](https://laiye-tech.feishu.cn/wiki/UDYIwG42pisBbFkJI39ctpeKnWh)
- 🔌 **API 接入文档**：[Open API 使用指南](https://laiye-tech.feishu.cn/wiki/PO9Jw4cH3iV2ThkMPW2c539pnkc)
- ✉️ **联系邮箱**：[global_product@laiye.com](mailto:global_product@laiye.com)
- 🌐 **公司官网**：[来也科技](https://laiye.com/)
- 🚀 **产品入口**：[国内版 ADP](https://adp.laiye.com/?utm_source=github) · [海外版 ADP](https://adp-global.laiye.com/?utm_source=github)

<p align="center">© 2026 来也科技Laiye.com 版权所有</p>
