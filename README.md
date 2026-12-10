# OneFact — API 契约单一事实源

> 规格改一行，SDK、测试、changelog 同源重编；破坏性变更自动拦下，每个版本封成可复现胶囊。

## 一句话

API 项目里，规格、SDK、测试、文档各写各的，改一处漏三处。半年后没人说得清
「这个客户端到底对应哪版契约」。OneFact 把**规格当唯一事实源**：所有下游产物
从它确定性编译，任何手改都会在契约测试里暴露；契约怎么变、该升哪个版本号，
由 diff 判据说了算；每个版本连产物带配方封进 Capsule，换机器能原样重放。

和相邻工具的区别：OpenAPI 回答「API 长什么样」，openapi-generator 能生成 SDK；
OneFact 回答「**这次改动该不该发、该发哪个版本、产物是不是从同一份契约来的**」——
它管的是契约的**演进纪律**，生成只是其中一环。

## 五个能力

| 命令 | 作用 |
| :--- | :--- |
| `init` | 生成一份示例规格，照着改 |
| `compile` | 规格 → Python SDK + 契约测试 + CHANGELOG，确定性字节输出 |
| `check` | 两版规格 diff：判破坏性/新增/修订，校验 semver 有没有撒谎（可叠加批准校验） |
| `approve` | 为破坏性变更签字：绑定规格哈希与破坏清单，多人可追加 |
| `adapt` | OpenAPI 3.x JSON → OneFact 规格（有损，如实报告丢弃项） |
| `snapshot` | 编译并封成 Capsule 胶囊（复用 ai-capsule 内核） |
| `verify` | 验胶囊完整性、判据漂移、环境漂移 |

外加一个可复用的 **GitHub Action**：PR 改规格自动跑门禁，破坏性变更未升 major 就卡住。
`compile` 支持 `--lang typescript --lang go`，同一份规格同时编出 Python / TypeScript / Go
三套 SDK，全部嵌同一个 `spec_hash`——同源编译是可验证的，不是宣传语。

## 快速开始

```bash
# 1. 生成规格并按需修改
python -m onefact.cli init --out spec.json
#   编辑 spec.json：api / version / types / endpoints

# 2. 同源编译（产物在 build/，不要手改）
python -m onefact.cli compile --spec spec.json --out build

# 3. 跑生成的契约测试：SDK 与规格漂移即失败
cd build && python -m unittest test_contract -q

# 4. 改规格后先过门禁（退出码 1 = 拒绝发布）
python -m onefact.cli check --spec new.json --prev spec.json

# 5. 封存这一版（需 ai-capsule 内核，见下）
python -m onefact.cli snapshot --spec spec.json --out build \
    --capsule petstore-1.0.0.capsule --root .
python -m onefact.cli verify petstore-1.0.0.capsule --root . --anchors --env
```

## 规格长什么样

```json
{
  "api": "PetStore",
  "version": "1.0.0",
  "baseUrl": "https://api.example.com/v1",
  "types": {
    "Pet": {
      "id":   {"type": "int",  "required": true},
      "name": {"type": "str",  "required": true},
      "tag":  {"type": "str",  "required": false}
    }
  },
  "endpoints": [
    {"name": "getPet", "method": "GET", "path": "/pets/{id}",
     "params": [{"name": "id", "in": "path", "type": "int"}],
     "returns": "Pet", "doc": "按 id 取宠物"}
  ]
}
```

基本类型：`str / int / float / bool / bytes / any`，以及 `list[Type]` 和已声明的
类型名。`in` 支持 `path / query / header / body`。规格不合法（未知类型、重名端点、
version 不是 x.y.z）直接拒绝编译，不产出半吊子代码。

## 接入现有 OpenAPI

已有 OpenAPI 3.x 规格不必重写，`adapt` 直接转换（只吃 JSON；YAML 先用任意工具转 JSON）：

```bash
python -m onefact.cli adapt --openapi openapi.json --out spec.json
python -m onefact.cli compile --spec spec.json --out build   # 接着照常用
```

`components.schemas → types`、`paths → endpoints`、`$ref` 解析、requestBody 展开为 body
字段、响应 200/201 → returns。**适配是有损的**，以下命令把损失摆到台面上，不静默吞掉：

- `oneOf/anyOf` 降为 `any`；`allOf` 只取首个成员
- `enum` / `minLength` 等约束丢弃；内联 `object` 降为 `any`
- 无 `operationId` 的端点用 `method_path` 生成名字

`--strict` 下只要有任何损失就退出码 1——适合要求零损的团队，接受损失的去掉该 flag。
转换后先看输出的 `lossyNotes` 再决定接不接受。

## 多语言 SDK（同源编译）

```bash
python -m onefact.cli compile --spec spec.json --out build \
    --lang typescript --lang go
# build/client.py + build/typescript/{types.ts,client.ts} + build/go/{model.go,client.go}
```

Python 默认生成（`--no-python` 可关）；TypeScript 用 `fetch`、Go 用 `net/http`，
都零第三方依赖。**三套 SDK 嵌同一个 `SPEC_SHA256`**，且共用同一份规格快照与
CHANGELOG——这是"同源"的硬证据：任一端漂移，`spec_hash` 就对不上。
生成物的语法由真实工具链验证过：Go 过 `go vet` + `go build`，TS 过 Node 类型剥离语法检查。

`snapshot` 也支持 `--lang`：多语言 SDK 一起进胶囊签名，换机器重放后逐字节比对
（实测 8 项签名全一致）。

## CI 集成（GitHub Action）

复制本仓库的 `.github/workflows/example.yml` 到你的 API 仓库，PR 改规格时自动守门：

```yaml
- uses: actions/checkout@v4
- uses: yimeng2026/onefact@v1
  with:
    base-spec: spec.json    # 基线（默认分支）
    head-spec: spec.json    # PR 中的版本
```

Action 把基线规格取出来，与 PR 版本跑 `python -m onefact.ci`，结果写进
GitHub Step Summary（✅/❌ + 逐条变更）。删端点只升 patch → 退出码 1、PR 卡住；
升 major → 通过。判定逻辑在纯函数 `onefact.ci.gate` 里，本地可跑道完全相同的结论：

```bash
python -m onefact.ci --base main-spec.json --head pr-spec.json --markdown
```

## 语义版本门禁（核心判据）

| 改动 | 级别 | 最低版本递增 |
| :--- | :--- | :--- |
| 删端点、改方法/路径 | 破坏性 | major |
| 删参数、改参数类型/位置 | 破坏性 | major |
| 新增必填参数/字段、可选变必填 | 破坏性 | major |
| 删类型/字段、改字段类型、改返回类型 | 破坏性 | major |
| 新增端点、新增可选参数/字段、新增类型 | 向下兼容新增 | minor |
| 仅 doc、错误码、baseUrl 变化 | 修订 | patch |

`check` 把 diff 判出的**要求档位**和你声明的**实际递增**比对：删了端点却只写
`1.0.1`，直接 `ok=false`、退出码 1。版本回退一律按破坏性处理。

## 人工批准：major 不能一个人说了算

版本号诚实只证明"没撒谎"，证明不了"有人同意过"。破坏性变更除了升 major，
可以要求**第二个人签字**，四道判据任一不满足即拒绝：

1. **内容绑定**：批准记录基线/新规格的稳定哈希，规格改一个字节签字即作废；
2. **清单绑定**：记录本次破坏性变更的指纹，批准时删 1 个端点、提交时删 3 个 → 作废；
3. **禁止自批**：变更作者不能给自己签字；
4. **人数与身份**：至少 N 名互不相同的批准人；可给白名单（对应 CODEOWNERS/配置），
   名单外的人签字不算数。

```bash
# 两人分别签（第二人带 --append），签字绑定到具体的 base/head 规格
onefact approve --prev spec-v1.json --spec spec-v2.json \
    --reviewer alice --author bob --comment "客户已迁移" --date 2026-12-10 \
    --out approval.json
onefact approve --prev spec-v1.json --spec spec-v2.json \
    --reviewer carol --author bob --date 2026-12-10 \
    --out approval.json --append

# 门禁叠加批准校验：要 2 名白名单内的批准人
onefact check --prev spec-v1.json --spec spec-v2.json \
    --approval approval.json --author bob --reviewers-required 2 \
    --allow-reviewer alice --allow-reviewer carol
```

Action 同样支持：`with:` 里传 `approval-file`、`reviewers-required`、
`allowed-reviewers`（逗号分隔），`author` 默认是 PR 作者。**不传 approval-file 就没有
这道检查**，老仓库零配置行为不变。

诚实边界：每条签名的 `signature` 是内容完整性校验（防文件被意外改动），
**不是密码学签名**——它不假装做了密钥管理。防伪造靠批准文件进版本库（commit 身份背书）
加 CI 白名单限制签字资格。判定是纯函数，本地和 CI 结论完全一致。

## 确定性：为什么 changelog 不写今天日期

产物进胶囊签名，要求同一份规格永远编译出同样字节。所以：

- 产物里不写当前时间、不写绝对路径、不写环境信息；
- CHANGELOG 的日期由 `--date` **显式传入**，不传就省略（同一规格今天编明天编哈希一致）；
- 规格快照去掉 `source` 元数据后排序序列化，换文件名不改变契约哈希。

## 胶囊闭环

`snapshot` 复用 [ai-capsule](https://github.com/yimeng2026/ai-capsule) 内核
（设 `CAPSULE_HOME` 或放在同级目录）。配方**自包含**：引用胶囊内的
`spec.snapshot.json` 而非机器上的原始路径，重放时内核先把快照还原到输出目录，
再从快照编译。有上一版时连 `prev.snapshot.json` 一起带上，CHANGELOG 也能逐字节复现。

```bash
# 换机器重放：签名逐字节比对，证明产物确实来自那份规格
PYTHONPATH=/path/to/ai-capsule python -m capsule.cli replay \
    petstore-1.0.0.capsule --work-dir /tmp/replay --root .
```

编译器代码（`onefact/*.py`）作判据锚点：代码改了，`verify --anchors` 报漂移。
环境差异分两级（同 ai-capsule）：Python 主/次版本、声明依赖变化判失败，
patch/架构差异只入 notes。

## 判据测试

```bash
python -m unittest discover -s tests -v    # 57 项，零外部依赖
```

覆盖：规格校验、哈希稳定性、各类破坏性/兼容性判定、semver 门禁拒绝撒谎、
生成测试真能跑过、changelog 确定性、CLI 全流程 + 胶囊重放闭环、
OpenAPI 适配（$ref/body/有损报告）、CI 门禁通过/拒绝两路径与退出码、
多语言后端（同源哈希/确定性/真实 go+node 工具链/含三语言的胶囊重放）、
人工批准（哈希绑定失效/清单外变更/自批拒绝/多人门槛/白名单/无批准向后兼容/CLI 闭环）。

## 依赖与边界

- Python 3.10+，零第三方依赖（SDK 用 `urllib`）。
- 胶囊功能需 `ai-capsule` 内核；没有它，`compile`/`check` 照常可用，只有
  `snapshot`/`verify` 报清晰错误。
- 这是最小 IR，不是 OpenAPI 替代品。真实项目写适配层把 OpenAPI/Protobuf 转成
  OneFact 规格即可接入同一套门禁与封存。

## 路线

- [x] v1.0 规格内核 + diff 门禁 + 同源编译 + 胶囊闭环
- [x] v1.1 OpenAPI 3.x 适配层 + GitHub Action 契约门禁
- [x] v1.2 TypeScript / Go SDK 编译后端（共用同一份规格与 diff）
- [x] v1.3 破坏性变更的人工批准流程（哈希绑定 + 禁止自批 + 多人门槛 + CI 白名单，本次）

MIT License.
