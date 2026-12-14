# 怎么写用例

这篇讲三件事：YAML 数据文件的字段、`expect` 断言 DSL、以及新增一个业务模块要动哪几处。
目标是**新增一条校验只改数据，不改 Python**；需要新的断言能力时才动内核。

## 1. 一条用例的生命周期

```
tests/data/xxx.yaml
   └─ core/data_loader.load_cases()      加载 + 静态校验（收集阶段，不是运行阶段）
        └─ pytest.mark.parametrize("case", ..., ids=case.id)   用例号即 pytest id
             └─ tests/support.run(case, client, registry, ctx)
                  ├─ core/allure_meta.apply(case)   报告标题/描述/Feature/Story/severity + YAML 原文附件
                  ├─ tests/support.invoke(case, …)  按 params.shape 调 apis 层发出真实请求
                  └─ core/verify.verify(case, resp, ctx)  按 expect 逐条断言
```

收集阶段就会失败的四种写法（刻意设计成这样）：

| 写法 | 报错 |
| --- | --- |
| 两条用例同一个 `id` | `用例 id 重复：P-R-001（… 与 …）` |
| `expect` 里只有 `status` | `只断言了状态码。框架要求至少一条业务断言…` |
| 断言键拼错，如 `field:` | `expect 含未知断言键 ['field']。可用：[...]` |
| 未知顶层字段，如 `request:` 写在顶层 | `第 3 条含未知字段 ['request']` |

## 2. 顶层字段

```yaml
- id: P-W-001            # 必填，全局唯一，报告标题与 -k 过滤都用它
  title: 创建文章-回读应一致   # 必填
  description: 可选，多行说明，进 Allure 描述区
  severity: critical     # blocker / critical / normal / minor / trivial，默认 normal
  feature: 文章 Post      # Allure 第二层，业务模块
  story: 创建与回读       # Allure 第三层，场景
  env: mock              # 限定环境；不匹配的用例在收集阶段自动 skip
  tags: [crud, write]    # Allure 标签，便于筛选
  params: { … }          # 怎么发请求
  expect: { … }          # 怎么断言
```

`env` 是这套框架里唯一"环境差异"的落点：写入类用例标 `env: mock`，
线上跑时就是一行 skip，不需要在用例代码里判断环境。

### 用例号命名约定

现有数据文件的编号规则，三段式：`资源-类型-序号`。

| 用例号 | 文件 | 含义 |
| --- | --- | --- |
| `P-R-00x` | `posts_read.yaml` | 文章读/过滤/嵌套 |
| `P-W-00x` | `posts_write.yaml` | 文章写（POST/PUT/PATCH/DELETE） |
| `T-R-` / `T-W-` | `todos.yaml` | 待办读 / 写 |
| `U-R-` / `U-N-` | `users.yaml` | 用户读 / 用户相关负向 |
| `N-V-` / `N-M-` | `negative.yaml` | 参数校验类 / 路由与方法类 |
| `A-00x` | `contract.yaml` | 契约类，mock 与线上都能跑 |

用例号同时是 pytest 的 parametrize id，所以 `pytest -k P-W-001`、Allure 标题 `[P-W-001] 创建文章-回读应一致`
和 `-k` 过滤都对得上——报障时一句话就能定位。

`tests/test_11_framework_units.py` 不在这套编号里：它是框架内核自测，不读 `tests/data`、不发请求，
里面的 `K-`/`V-` 只是临时构造数据的名字。新增业务模块从 `test_12` 起编号，别和它抢。

## 3. `params`：怎么发请求

`shape` 决定调用形态，`tests/support.invoke()` 里逐一对应到 `apis/` 层方法：

| shape | 需要的键 | 实际调用 | 用于 |
| --- | --- | --- | --- |
| `list` | `resource`、`query`（可选） | `api.list(**query)` | 列表与过滤 |
| `detail` | `resource`、`target_id` | `api.get(target_id)` | 单资源读取 |
| `create` | `resource`、`payload` | `api.create(payload)` | POST |
| `replace` | `resource`、`target_id`、`payload` | `api.replace(id, payload)` | PUT 全量 |
| `patch` | `resource`、`target_id`、`payload` | `api.update(id, payload)` | PATCH 局部 |
| `delete` | `resource`、`target_id` | `api.remove(id)` | DELETE |
| `raw` | `request`（`method/path/params/json/headers`） | `client.request(**request)` | 契约类、负向类、要绕开接口对象的场景 |

`resource` 必须落在 `tests/support.KNOWN_RESOURCES`（`posts / users / todos / comments`）里，
写错会在收集阶段报"声明了未注册的接口对象"。

嵌套路由（`/posts/1/comments`、`/users/1/posts`）用 `raw`，或者在 `apis/` 里加一个方法后用 `raw` 保持数据简洁。

## 4. `expect`：怎么断言

`core/verify.py` 按固定顺序执行，每个键都是一个 Allure step，报告里能逐条看到"过了哪几条"。

| 键 | 值 | 语义 |
| --- | --- | --- |
| `status` | `201` | 期望状态码，缺省按 200 处理 |
| `elapsed_ms` | `800` | 本用例的响应时间预算；不写则用环境的 `max_elapsed_ms` |
| `schema` | `post` | 整个响应体符合 `data/schemas/post.schema.json` |
| `schema_item` | `user` | 响应是数组，且**每个元素**都符合该契约 |
| `fields` | 列表 | 业务字段断言，见下 |
| `count` | 映射 | 列表口径：`equals` / `min` / `max` / `unique_by` / `sorted_by` |
| `error_contains` | `"userId"` 或列表 | 错误响应文本（小写匹配）应包含关键字 |
| `no_leak` | `true` 或词表 | 响应体不得出现堆栈/SQL/`password`/`secret` 等；不写词表用默认表 |
| `read_back` | 映射 | 写操作后回读，见下 |
| `allow_status_only` | `true` | 显式放行"只断状态码"，仅用于健康检查类用例 |

### `fields` 每一项

```yaml
- { path: address.city, equals: Gwenborough }     # 值相等
- { path: userId, type: integer }                 # 类型名见 core/assertions._TYPE_MAP：
                                                  # str/string int/integer float number
                                                  # bool/boolean list/array dict/object null
- { path: email, regex: "@" }                     # 正则（必须是字符串字段）
- { path: completed, exists: true }               # 字段存在 / exists: false 断言不存在
- { path: status, one_of: [ok, UP] }              # 枚举
- { path: tags, contains: "pytest" }              # 列表/字符串包含
- { path: id, not_equals: 0 }
- { path: title, label: "标题不应为空" }           # label 只用于失败信息，更 human
```

`path` 支持四种简写，由 `core/assertions._to_jsonpath` 归一化：`id`、`address.geo.lat`、
`[*].userId`（对列表每个元素生效，会逐个校验）、`[0].title`。

### `read_back`

```yaml
read_back:
  path: /posts/{id}          # {id} 用响应体里的 id 替换；DELETE 这类不回传对象的用 params.target_id
  status: 404                # 默认 200；删除后用 404 证明真的没了
  schema: post
  fields: [{ path: title, equals: "改后的标题" }]
  equals_response: true      # 回读结果应与写响应深度一致
  ignore: [id, createdAt]    # equals_response 时忽略服务端生成字段
```

这一条是"201 但没落库"这类问题唯一能被抓住的地方，写入类用例建议必写。

## 5. 新增一个业务模块（以 albums 为例）

1. `data/schemas/album.schema.json`：写结构契约（required、类型、`additionalProperties: false`）。
2. `apis/album_api.py`：

   ```python
   class AlbumApi(ResourceApi):
       collection = "albums"
       schema = "album"
       label = "专辑"

       def valid_payload(self, **overrides):
           payload = {"userId": 1, "title": "默认专辑"}
           payload.update(overrides)
           return payload
   ```

3. `mocks/store.py` 的 `seed()` 里加数据集，`mocks/app.py` 的 `SPECS` 加校验规则、`register()` 注册路由。
4. `tests/data/albums.yaml` 写数据；`tests/test_12_albums.py` 用三行体（`test_11` 是框架内核单测，别占号）：

   ```python
   @pytest.mark.parametrize("case", load_shape("albums.yaml", "list"), ids=ids)
   def test_list(case, client, registry, ctx, fresh_data):
       run(case, client, registry, ctx, resource="albums")
   ```

5. `conftest.py` 加一个 `albums` fixture 并登记进 `registry`，`tests/support.py` 的 `KNOWN_RESOURCES` 补名。
6. 依次跑：`ruff check .`（代码规矩）→ `python scripts/check.py`（数据与契约引用、Mock 行为）→
   `pytest -q`（含 `tests/test_11_framework_units.py` 那 112 条内核单测，它们不打网络）→
   想看新资源有没有被框架代码覆盖再加 `pytest -q --cov`。

## 6. 写用例时的几条经验

- **断言要能指出方向**：`assert 200 == 201` 没意义，框架的每条断言都带上"期望/实际/可用字段/响应预览"，
  失败信息直接可读，不用回头加 print。
- **不要在数据里塞 Python 表达式**：`expect` 只能描述数据能描述的事；需要循环、随机、跨资源比对时，
  写成 `flows/` 或 `test_0x_*.py` 里的显式用例，别把 DSL 膨胀成脚本语言。
- **写入类用例必须带 `fresh_data`**（fixture）：它把 Mock 复位到种子基线，`count` 这类绝对值断言才成立。
  忘了带的话 `tests/test_08_state_isolation.py` 演示过后果。
- **新增断言键要三处同步**：`core/verify.py` 的分支、`core/data_loader.py` 的 `_ALLOWED_EXPECT`、
  `tests/test_11_framework_units.py` 的 DSL 一致性用例。第三处是参数化遍历 `_ALLOWED_EXPECT` 的，
  登记了键却没实现就会直接红——这条漂移是最难靠人发现的。
- **别把敏感信息写进 YAML**：需要鉴权时用 `config/headers.yaml` 里的头名 + 环境变量注入值，
  配置文件与用例数据里不出现 token。
