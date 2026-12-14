# 排障手册

先说框架的取证约定，因为它决定了"该看哪里"：

- 用例失败时，终端会多出一段 **接口日志（失败前 60 行）** section，Allure 里同名附件，
  里面是这条用例的每一次 `→ METHOD url params/json` 与 `← 状态码 url 耗时 body`（含重试）。
- 每条数据驱动用例还带 **用例数据（YAML 原文）** 附件，报告的 step 与断言键一一对应。
- 所以定位顺序是：**先看请求发了什么 → 再看响应回了什么 → 最后才看断言代码**。
  绝大多数"用例红了"是前两步之一，而不是断言写错。

```bash
LOG_LEVEL=DEBUG pytest -q -k P-W-001        # 需要完整响应体时
pytest -q --selftest-failure -m selfcheck  # 演练一次失败，检查取证链路是否完好
```

## 1. 用例根本没跑就报错（收集期）

| 报错 | 原因 | 处理 |
| --- | --- | --- |
| `未知环境 'pre'，可选：mock, online, staging` | `--env`/`TEST_ENV` 写了没登记的环境 | 在 `config/settings.yaml` 的 `environments` 加一段，或用已有的名字 |
| `用例 id 重复：P-R-001（… 与 …）` | 两条用例同号 | 用例号是主键也是 pytest id，按 `docs/writing_cases.md` 的编号规则改 |
| `只断言了状态码。框架要求至少一条业务断言` | 数据偷懒 | 加 `schema` / `fields` / `count` / `read_back` 任一项；确实是健康检查才用 `allow_status_only: true` |
| `expect 含未知断言键 ['filed']` | 断言键拼错 | 按 `_ALLOWED_EXPECT` 改；若要新增断言能力，见下节 |
| `以下用例声明了未注册的接口对象：['album']` | `params.resource` 不在 registry | 补 `apis/` + `conftest.registry` + `KNOWN_RESOURCES` |
| `未找到结构契约 'pos'，已有：[...]` | schema 名拼错或文件没加 | 改 `expect.schema`，或在 `data/schemas/` 补文件 |

这类错误**不会污染结果**，也不会等到跑完才暴露——这是设计意图：绿色但什么都没验的用例比红灯更危险。

## 2. 连接不上

- `requests.exceptions.ConnectionError`：框架刻意不做静默兜底，连不上就是连不上。
  先确认环境：`mock` 环境下 Mock 是自己起的，`8765` 被别的进程占用时 launcher 会换端口重试；
  如果日志里是 `Mock Server 在 20.0s 内未就绪` 或 `健康检查失败（http://127.0.0.1:xxxx）`，
  手动验一次：

  ```bash
  python -m mocks                # 前台起 Mock，MOCK_HOST/MOCK_PORT 可改
  curl http://127.0.0.1:8765/__admin/health   # 期望 {"status":"ok"}
  curl http://127.0.0.1:8765/__admin/state    # 看数据条数与 next_id，确认是不是你预期的那份数据
  ```

- `非法 base_url：'127.0.0.1:8765'，必须是 http(s) 开头的完整地址`：`--base-url` 少写协议头。
- `禁止请求非目标主机的绝对地址：https://other.host/x（白名单 host：…）`：
  用例里写了跨主机的绝对 URL。框架默认拦截，是为了防止带凭据的请求被重定向到别的域名。
  真要跨主机就在 `config/settings.yaml` 里换环境，别绕过这层。

## 3. 结构契约不符（`schema` / `schema_item`）

失败信息长这样：

```
结构契约校验失败（post），共 2 处：
  - $.id: '12' is not of type 'integer'
  - $.title: 'too long' is not valid under any of the given schemas
```

`schema_item` 的版本会带下标和 id，方便在 200 条数据里定位是哪一条：

```
3/200 项不符合契约 comment：
  - 第 7 项(id=8): $.email: 'x' does not match '…'
```

判读：

- **类型漂移**（`id` 变字符串、`completed` 变 `"true"`）：服务端序列化改了，或前端拿 JSON 字符串硬转。
  这类问题只有契约断言能抓——状态码照样 200。
- **字段消失/新增**：先确认是接口变更还是这次跑的环境不对（`mock` 的字段集比线上一条条对照）。
- 如果确实是上游有意变更：改 `data/schemas/*.json`，并在 PR 描述里写明"契约变更"，
  用例数据不用动。schema 文件是唯一允许被"改绿"的地方，改了要有理由。

## 4. 字段取不到值

```
字段取不到值：address.citu
  实际结构 keys=['id', 'name', 'username', 'email', 'address', 'phone', 'website', 'company']
  预览：{"id": 1, …}
```

信息里给了 keys，九成是路径拼错。`fields` 的 `path` 支持 `a.b`、`[*].b`、`[0].b` 三种简写：
`[*]` 表示"列表每个元素都逐个断言"，只在列表接口上用；对单个对象写 `[*]` 会走 JSONPath 的
通配取值，路径含义变模糊，容易写出看不出差别的断言。

## 5. 写入类用例在线上环境失败

现象：`read_back` 报 404，或 `count` 少一条。

原因：JSONPlaceholder 的 `POST` 返回 201 但不落库。所有写入类用例在 YAML 里标了 `env: mock`，
`pytest --env online` 时它们应当是 **skip 而不是 fail**。

- 如果线上跑出了 fail：检查这条用例是不是漏了 `env: mock`（`python scripts/check.py` 会列出环境分布）。
- 如果本地跑 `--env mock` 也 404：先看 `read_back.path` 里的 `{id}` 有没有替换成功
  （响应体没 id 时框架会退到 `params.target_id`，两个都没有时报"无法回读"）。

## 6. 并发随机红、串行全绿

按这个顺序排查：

1. `pytest -q -p no:xdist`（或去掉 `-n`）复现，确认只有并发出问题；
2. 看红的那条是否**没有声明 `fresh_data`**：它断言的是绝对数量/绝对内容，就会被别的用例留下的数据影响；
3. 分片方式：CI 用 `--dist loadscope`（同一个类落同一个 worker），
   用 `--dist load` 时同一业务模块的用例会被打散，多个 worker 各自复位、各自写数据，绝对值断言必炸；
4. 端口：xdist 下每个 worker 独占一个 Mock 端口（`8765 + worker序号 + 1`），
   如果你手动起了一个 `python -m mocks` 又被某个 worker 复用，那条 worker 的数据复位会影响同端口的人——
   并发跑之前先关掉手工起的 Mock。

## 7. 重试、耗时与预算

- `attempts` 字段（响应附件里"重试记录：N 次"）来自 urllib3 的真实 history。
  `attempts == 1` 说明根本没重试：方法不在可重试集合里（POST/PUT/PATCH 默认不重试，避免重复写入）。
- `响应超时风险：… 实际 9213ms，阈值 8000ms`：环境级预算来自 `settings.yaml` 的 `max_elapsed_ms`，
  单条用例可用 `expect.elapsed_ms` 覆盖。先判断是不是外网抖动（online 腿常见），再判断是不是接口真慢。
- `单条用例请求数已达上限 40（MAX_HTTP_REQUESTS）：GET … 未发出`：
  这条用例在一条里发了太多请求（循环翻页没设边界、或写了死循环）。CI 的门禁腿默认开了这个预算。
- `响应体 1048576 B 超出预算 524288 B，可能引入了全表返回`：性能类隐患，属于真实缺陷，不要调大预算了事。

## 8. 报告与日志

- `allure serve` 打不开：先确认它需要 Java；再看结果目录是否真的存在。
  **没加 `--alluredir` 就不会有任何结果文件**，这是"报告空白"最常见的来源：

  ```bash
  pytest -q --alluredir=report/allure-results
  allure serve report/allure-results        # 起临时服务并打开浏览器
  allure generate report/allure-results -o report/html --clean   # 生成静态目录
  ```
- 中文乱码：框架会把 stdout 重配成 UTF-8；如果仍乱码，检查终端代码页
  （Windows：`chcp 65001`），CI 里设 `PYTHONIOENCODING=utf-8`。
- `LOG_LEVEL=WARNING` 时控制台很安静是故意的：内存缓冲始终以 DEBUG 收全量，失败取证不受控制台级别影响。

## 9. CI 侧

| 现象 | 处理 |
| --- | --- |
| `static-check` 红、测试没跑 | 数据/配置问题，本地 `python scripts/check.py` 复现，比 CI 快 |
| `mock-linux` 红 | 真门禁，看 Job Summary 的失败明细 → 下载 `allure-results-mock-linux` → `allure serve` |
| `online` 红但 mock 绿 | 大概率是上游数据量/字段变了，或外网抖动；这条腿 `continue-on-error`，不阻塞合并，但要当天看清是哪种 |
| `mock-windows` 红、Linux 绿 | 平台差异（编码、端口、路径分隔符）；本地 `pytest -q -n 2 --dist loadscope` 先看能否复现 |
| 报告 job 里 `gh-pages` 推送失败 | Workflow permissions 需要 `contents: write`；私有仓库首次发布常见 |
| Allure CLI 下载失败 | 固定版本 `2.29.0` 的 release 包拉不到（网络/镜像）；可换 `simple-invest/allure-action` 或自建镜像层 |
| `Unable to find any artifacts for the associated workflow` | 测试腿没产出结果（多为收集期就崩）；先看该腿日志开头 |

## 10. 静态检查与覆盖率

| 现象 | 处理 |
| --- | --- |
| `ruff check .` 报 `I001` / `F401` / `UP035` | 都是可自动修的：`ruff check --fix .`；剩下的是 `SIM`/`RUF` 类需要人判断的写法，改法见 `ruff.toml` 的规则说明 |
| 升级到新版 ruff 后突然一片红 | 规则集随版本增删，先固定回 `requirements-dev.txt` 里的版本，确认代码本身没问题再逐条评估要不要 ignore |
| `pytest --cov` 报 `unrecognized arguments` | 没装开发依赖：`pip install -r requirements-dev.txt`（镜像里刻意不装，见 Dockerfile 注释） |
| 覆盖率下降但用例还是全绿 | 说明新增了没被任何用例走到的分支：`coverage report -m` 直接给出缺的行号，补用例而不是补注释 |
| `mocks/__main__.py` 常年 0% | 它是 `python -m mocks` 的手工入口，用例走不到，属预期；别为了凑数把它塞进某个用例 |

覆盖率口径由 `.coveragerc` 定义：只统计 `core / apis / flows / mocks` 四层，
`tests/` 与 `conftest.py` 是调用方，进分母只会稀释信号。

## 11. 要新增一种断言能力

不要往用例里塞 Python 条件。三步：

1. `core/assertions.py` 加一个 `assert_xxx(...)`，失败信息必须含"期望/实际/上下文"；
2. `core/verify.py` 的 `verify()` 里加一个分支，并把键名加进 `unknown_check` 的 `implemented` 集合
   与 `core/data_loader.py` 的 `_ALLOWED_EXPECT`；
3. 在 `tests/data/` 至少写一条真实用例覆盖它，并在 `docs/writing_cases.md` 的键表里补一行。

漏掉第 2 步有两道闸：`python scripts/check.py` 会说"断言键未被 verify 实现"，
`tests/test_11_framework_units.py` 的 DSL 一致性用例参数化遍历 `_ALLOWED_EXPECT`，
新加的键只要没实现就直接红，不需要再补一条用例。
漏掉第 3 步会多出一个没有用例使用的键——自检脚本的度量表里能看出来。
