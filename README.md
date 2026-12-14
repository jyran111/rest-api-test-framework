# REST 接口自动化测试框架（Python + Pytest + Requests + Allure）

以公开 API（JSONPlaceholder）为被测目标的一套完整接口自动化工程：分层解耦、YAML 数据驱动、
多层断言（不止状态码）、本地 Mock 与线上真接口双模式、Allure 中文报告、GitHub Actions / Jenkins 门禁。

麻雀虽小，五脏俱全——四个设计目标对应四块可交付物：

| 目标 | 落地位置 | 关键实现 |
| --- | --- | --- |
| 分层设计 | `config → data → core → apis → flows → tests → mocks` | 依赖单向向下，用例层不出现 `requests`，接口层不出现断言 |
| 数据驱动 | `tests/data/*.yaml`（52 条用例）+ `core/data_loader.py` | 用例即数据；加载阶段就拒绝"只断状态码""断言键拼错""id 重复" |
| 断言与报告 | `core/assertions.py` + `core/verify.py` + `core/metrics.py` + `data/schemas/*.json` + `tests/test_11_framework_units.py` | JSON Schema 结构契约、JSONPath 业务字段、响应头/体积预算、写后回读、数量口径、敏感信息泄露、耗时预算与 P50/P95/P99 性能基线；内核本身有 121 条不打网络的单测兜底 |
| 安全与鉴权 | `apis/auth_api.py` + `core/client.py` + `tests/test_12_auth_rbac.py` | Bearer Token 登录/过期/注销全生命周期、RBAC 401/403 越权拦截、日志与 Allure 附件自动脱敏（防明文密码/Token 落盘） |
| CI 集成 | `.github/workflows/*.yml`、`Jenkinsfile`、`Dockerfile` | 静态自检（ruff + `check.py`）→ 矩阵执行（Mock 门禁 / 跨平台 / 线上契约）→ Allure 报告发布 |

## 1. 跑起来

需要 Python 3.10+（CI 用 3.12）。

```bash
python -m venv .venv
source .venv/Scripts/activate          # Windows Git Bash；Linux/macOS 用 .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-dev.txt    # 可选：ruff + pytest-cov，CI 门禁腿用的就是这一份

pytest -q                              # 默认 mock 环境，本机起 Mock Server，4 秒内跑完
python scripts/check.py                # 不跑用例的离线自检：数据格式、契约引用、Mock 行为
ruff check .                           # 代码静态检查：规则集与取舍见 ruff.toml
pytest -q --cov                        # 框架四层覆盖率：口径见 .coveragerc
```

看报告（需要 Java 与 [Allure CLI](https://github.com/allure-framework/allure2/releases)）：

```bash
pytest -q --alluredir=report/allure-results
allure serve report/allure-results     # 浏览器自动打开；报告层级为 Epic → Feature → Story → 用例
```

## 2. 分层与依赖方向

```
config/       settings.yaml（多环境）· headers.yaml（公共请求头）
data/schemas/ post/user/todo/comment/error/health 的 JSON Schema——接口"应该长什么样"
core/         与业务无关的内核：配置加载、HTTP 客户端、断言库、数据加载、expect 执行器、日志、Allure 元数据
apis/         接口对象（Page Object 的接口版）：list/get/create/replace/update/remove + 嵌套资源
flows/        业务流程编排：发布→修订→下线、创建→完成待办、用户维度汇总
tests/        用例（薄）+ tests/data（YAML 厚）+ test_11（框架内核自测，不打网络）
mocks/        本地假服务：可写、可复位、比线上更严格
质量口径      ruff.toml（静态检查规则集）· .coveragerc（覆盖率只算框架四层）· requirements-dev.txt（工具依赖，不进镜像）
```

依赖只能向下：`tests` 用 `apis/flows/core`，`apis` 只用 `core`，`core` 不认识任何业务资源。
新增一个业务模块 = 加一个 `apis/xxx_api.py` + 一个 schema + 一个 YAML，内核不动。

## 3. 为什么要有 Mock 环境

JSONPlaceholder 线上是只读快照：`POST /posts` 返回 201，但数据不落库，再 `GET /posts/{新id}` 就是 404。
"接口回了 201"和"数据真的存下来了"是两件事——只对着线上跑，写入类用例只能退化成断状态码。

| | mock（默认，CI 门禁） | online（参考对照） |
| --- | --- | --- |
| 写入 | 落库，可回读、可 PUT/PATCH/DELETE | 返回 201 但不落库 |
| 状态复位 | `POST /__admin/reset`，每条用例前复位 | 不提供 |
| 校验严格度 | 405/422/未知字段/外键/长度都管，统一 `{"error": ...}` | 宽松，写请求几乎照单全收 |
| 外网依赖 | 无 | 有（偶发 5xx、限流、时区导致的耗时抖动） |
| 用例规模 | 214 条中 213 条执行（演练用的自检用例默认 skip），含 121 条不打网络的框架内核单测 | 146 条执行、68 条自动 skip；CI 的 online 腿只跑 17 条只读契约 |

线上不该跑的写入用例通过 YAML 里 `env: mock` 声明，由 `pytest_collection_modifyitems` 在收集阶段
打 skip 标记——**环境适配写在数据里，用例文件里看不到 if-else**。

Mock 比线上更严格是刻意的：真实项目里的预发环境也会做参数校验、返回结构化错误，
负向用例（422 缺字段、405 方法不支持、路径参数非数字、错误体不泄露堆栈）只有在这样的环境里才有意义。

## 4. 一条用例长什么样

`tests/data/posts_write.yaml`：

```yaml
- id: P-W-001
  title: 创建文章-回读应一致
  feature: 文章 Post
  story: 创建与回读
  severity: critical
  env: mock
  tags: [crud, write]
  params:
    shape: create
    resource: posts
    payload: { userId: 1, title: "自动化创建", body: "由框架写入" }
  expect:
    status: 201
    schema: post
    fields:
      - { path: title, equals: "自动化创建" }
      - { path: userId, type: integer }
    read_back:                      # 关键：写完再查，确认服务端真的持久化了
      path: /posts/{id}
      schema: post
      equals_response: true
      ignore: [id]
```

`tests/test_02_posts_write.py` 的用例体只有三行：

```python
@pytest.mark.parametrize("case", load_shape("posts_write.yaml", "create"), ids=ids)
def test_create_case(case, client, registry, ctx, fresh_data):
    run(case, client, registry, ctx, resource="posts")
```

断言 DSL 的键、形态（shape）词表、新增资源的步骤见 [docs/writing_cases.md](docs/writing_cases.md)。

## 5. 断言层次

| 层次 | 写法 | 抓到的问题 |
| --- | --- | --- |
| 状态码 | `status: 201` | 最弱的一层，框架禁止只用它 |
| 结构契约 | `schema: post` / `schema_item: user` | 字段增删、类型漂移（`id` 变字符串、`completed` 变 `"true"`） |
| 业务字段 | `fields: [{path, equals/type/regex/one_of/contains/exists}]` | 值错、关联错（`userId` 指向不存在的用户） |
| 列表口径 | `count: {min/max/equals, unique_by: id, sorted_by: id}` | 过滤条件失效返回全表、分页重复、排序丢失 |
| 写后回读 | `read_back: {path, schema, fields, equals_response}` | 201 但没有落库、PATCH 覆盖了不该覆盖的字段 |
| 错误语义 | `error_contains: "userId"` + `schema: error` | 报错没说到点上、错误体结构不统一 |
| 信息安全 | `no_leak: true` + `ApiClient` 自动脱敏 | 响应体防堆栈/SQL 泄露，且请求日志与 Allure 附件自动对 `Authorization`/`password`/`access_token` 等敏感凭据打码 |
| 响应头契约 | `headers: {Content-Type: application/json, X-Request-Id: {regex: ...}}` | 大小写不敏感校验 `Content-Type`/`WWW-Authenticate`/`Allow`/`X-Request-Id` 等协议头 |
| 性能与体积 | `elapsed_ms: 800` + `max_bytes: 2048` + `--perf-report` | 单接口耗时与响应体积预算兜底，并在会话收尾输出各端点 P50 / P95 / P99 性能基线表 |

## 6. 运行方式速查

```bash
pytest -q --env online                       # 换环境（也可用 TEST_ENV 环境变量）
pytest -q --base-url http://10.0.0.8:8080    # 临时指向某个联调环境，不改配置文件
pytest -q -k P-W-001                         # 用例号过滤（parametrize 的 ids 就是用例号）
pytest -q -m security                         # 只跑鉴权、RBAC 越权与凭据脱敏用例
pytest -q --perf-report=report/perf.md        # 输出各接口 P50/P95/P99 性能基线 Markdown 报告
pytest -q --feature 用户                       # 按业务模块过滤
pytest -q -n auto --dist loadscope            # 并发：按类分片，每个 worker 独占一个 Mock 端口
pytest -q --keep-data                         # 跳过数据复位，复现顺序依赖
pytest -q -m selfcheck --selftest-failure     # 演练失败留痕链路（CI 演示工作流用的就是它）
ruff check .                                  # 静态检查；ruff.toml 里写了为什么只 lint 不 format
pytest -q --cov                               # 框架四层覆盖率（.coveragerc 定口径，用例层不计分母）
coverage report -m                            # 覆盖率缺哪几行
MAX_HTTP_REQUESTS=40 pytest -q                # 单用例请求预算，防失控循环
LOG_LEVEL=DEBUG pytest -q                     # 打印完整响应体
```

失败时不用重跑：`conftest.py` 的 hookwrapper 会把该用例的**接口日志尾部 60 行**（含每次请求/响应/重试）
同时附到 Allure 与 pytest 终端 section；再加上"用例数据（YAML 原文）""请求 #N""响应 #N"三类附件。
按失败类型查处置方式见 [docs/troubleshooting.md](docs/troubleshooting.md)。

## 7. CI

`.github/workflows/api-test.yml`（三条腿，`fail-fast: false`）：

- `static-check`：`ruff check .` → `python scripts/check.py --summary`，秒级拦住代码与数据问题，
  用例还没跑就知道"断言键拼错了""契约文件不存在""某个模块导入即报错"
- `test` 矩阵：`mock-linux`（**门禁**，`-n auto --dist loadscope`，`MAX_HTTP_REQUESTS=40`，带 `--cov`，
  覆盖率总数写进 Job Summary、coverage.xml 存工件）、
  `mock-windows`（跨平台，非阻塞）、`online`（只读契约，非阻塞）
- `report`：合并各腿 `allure-results` → 继承 `gh-pages` 的 `history/`（报告带趋势图）→
  `allure generate` → main 分支发布到 GitHub Pages，PR 只存工件

`.github/workflows/demo-failure.yml` 定期把 CI 弄红一次，并**自动校验证据链**：JUnit 里有断言原文、
Allure 结果里挂着日志附件、报告能生成。红灯链路长期没人验证，真出事时它就是坏的。

报告渲染逻辑抽在 `.github/workflows/allure-report.yml`（`workflow_call`），两条流水线共用。

其他入口：`Jenkinsfile`（声明式，Mock 门禁 + 线上契约 `catchError` 转 UNSTABLE）、
`Dockerfile`（`docker run --rm api-test` 即全量跑）。

仓库设置：`Settings → Pages → Source: GitHub Actions`；可选 secret `JP_ADMIN_TOKEN`。
**任何凭据都从环境变量注入，配置文件与工作流里不出现明文**；客户端还会拦截跨主机请求，
避免凭据被重定向带到别的域名。

> 诚实说明：本机实测过的部分——`ruff check .` 零告警、`pytest -q` 213 passed（含 `-n 4 --dist loadscope` 并发通过）、`pytest -q --cov` 框架四层覆盖率 92%、
> `python scripts/check.py` 退出 0、RBAC 401/403 越权与日志脱敏验证、P50/P95/P99 性能基线导出、失败演练的 JUnit 与 Allure 附件链路；三条工作流的 YAML 已过 PyYAML 解析，
> 其中覆盖率与 lint 步骤用的就是上面这些命令。
> 但 Actions 实际运行、Pages 发布、Jenkinsfile 的 Groovy 解析与镜像构建需要在你 fork / 自己的 Jenkins 上
> 跑一次才算验证过；出错时按 [docs/troubleshooting.md](docs/troubleshooting.md) 第 9、10 节排查。

## 8. 几个值得问的设计取舍

- **接口对象层存在的意义**：用例里写 `posts.list_of_user(1)` 而不是 `client.get("/posts", params=...)`，
  URL、schema 名、合法载荷模板收敛到一处；接口改路径或改字段名时，改动落在 `apis/` 与 schema，
  46 条 YAML 大多不用逐条跟着改。
- **为什么自己写 expect DSL 而不直接堆 pytest 断言**：断言能力集中在 `core/verify.py`，
  新增一种校验（比如回读）只加一个分支，所有 YAML 立刻复用；同时能在收集阶段判定
  "这条用例只断了状态码"并拒绝它——绿色但没验东西的用例比红灯更危险。
- **数据隔离三层**：`fresh_data`（用例前复位，写入类必须显式声明）→ autouse `recycle_created_resources`
  （用例后回收 POST 出来的资源）→ `no_autocleanup`（故意留脏数据）。
  `tests/test_08_state_isolation.py` 把"没有复位会怎样"做成三步可复现的教学用例。
- **xdist 端口独占**：早期并发随机红，原因是多个 worker 复用同一个 Mock，一个复位清掉别人的基线。
  现在 worker 按 `PYTEST_XDIST_WORKER` 分配端口，启动异常会冒泡、失败自动换端口重试。
- **重试看得见**：`attempts` 从 urllib3 的 `Retry.history` 读出来，`tests/test_06_contract.py` 断言
  `attempts == 3` ——证明重试真的发生了，而不是"配置了但没生效"。
- **JSONPath 简写**：`userId`、`address.city`、`[*].userId`、`[0].title` 都能写，由 `_to_jsonpath` 归一化，
  避免每条断言都背一遍 `$.data[?...]`。
- **裁判也要被考**：`tests/test_11_framework_units.py` 拿断言库、数据加载器、配置加载器本身开刀——
  喂假的 `ApiResponse` 而不是发真请求，112 条 0.3 秒跑完。它专门盯"绿色但没验东西"这类失效：
  拼错的断言键、写成列表的 `count`、`allow_status_only` 的放行边界、只收一个键的 `_ALLOWED_EXPECT`
  与 `verify` 实现是否对得上（这条最容易漂移：加了数据键忘了加分支，用例就会静默通过）。
- **只上 lint，不上 formatter**：`ruff check` 进 CI，`ruff format` 故意不进。格式化器会把
  `assert x == y, (长消息)` 拆成 `assert (\n x == y\n ), 长消息`——这套框架的报错文案是资产，
  换行位置按可读性手工排，不该被列数规则牵着走（`ruff.toml` 里逐条写明了忽略项的理由）。

## 9. 已知局限

- Mock 是为这批用例写的，不是通用 JSONPlaceholder 克隆：`_links` 之类的真实响应没有，
  查询参数只支持已登记的过滤键，未知参数按线上行为忽略。
- 线上 `POST /posts` 返回的 `id` 是字符串 `"101"`，框架按实际行为断言而不是按"应该"断言，
  所以线上契约里刻意不做写入类校验。
- Allure 报告合并三条腿后只有一份 `environment.properties`，`report` job 会改写成矩阵视角；
  想看单环境细节请进对应 job 的工件。
- 开发机没装 Allure CLI，因此本地只验证到"结果文件与附件正确生成"（`*-result.json` 里能看到
  请求/响应/日志附件），HTML 渲染这一步要在装了 CLI 的机器上跑。
- `gh-pages` 趋势图依赖上一次发布成功，首次运行从零开始。
- CI 的 `peaceiris/actions-gh-pages@v4` 需要 `GITHUB_TOKEN` 有写 `gh-pages` 分支权限，
  私有仓库首次会失败一次，按日志提示开权限即可。
- 覆盖率只统计框架四层（`.coveragerc` 的 `source`），`tests/` 与 `conftest.py` 是调用方、不进分母；
  `mocks/__main__.py` 是 `python -m mocks` 的手工入口，用例跑不到，因此常驻 0%。
- `ruff` 锁在 0.8.6：规则集会随版本增删，升级前要本地跑一遍再改 `requirements-dev.txt`，
  否则 CI 会因为一条新规则突然变红。

## 10. 规模与耗时

| 指标 | 数值 |
| --- | --- |
| 收集用例 | 214 条（52 条 YAML 数据驱动 + 121 条框架内核单测 + 41 条流程/契约/鉴权与框架自检） |
| mock 环境 | 213 passed / 1 skipped（自检用例），串行与 `-n 4 --dist loadscope` 均在 5s 内完成 |
| online 环境 | 仅执行跨环境只读/内核用例，Mock 专属写入与鉴权用例自动 skip；CI 的 online 腿只跑 17 条只读契约 |
| 框架四层覆盖率 | 92%（core 95%+、apis 88%+、flows 100%、mocks 87%+），门禁腿产出 coverage.xml |
| 代码量 | 框架内核 1977 行、用例与装配 1671 行、数据与契约 882 行、CI 与脚本 1037 行 |
