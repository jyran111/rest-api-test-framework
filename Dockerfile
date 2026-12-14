# 接口自动化套件容器镜像：CI 之外给本地/私有流水线用。
#
#   docker build -t api-test .
#   docker run --rm api-test                                     # Mock 全量用例（默认）
#   docker run --rm api-test tests/test_06_contract.py -q        # 参数原样透传给 pytest
#   docker run --rm -e TEST_ENV=online api-test -q -m contract    # 线上只读契约
#   docker run --rm -p 8765:8765 --entrypoint python api-test -m mocks   # 只起 Mock，供手工调接口
#
# 报告不在镜像里渲染：Allure HTML 需要 Java，交给 CI 的 report job 统一生成更省一层镜像。
# 需要带走结果时挂目录：docker run --rm -v $PWD/report:/app/report api-test -q --alluredir=report/allure-results
# ENTRYPOINT 已是 `python -m pytest`，所以 -m 是 pytest 的 marker 表达式；要按文件跑就写文件路径。
# 凭据不进镜像：运行时 `-e JP_ADMIN_TOKEN=...` 注入（见 config/headers.yaml 的约定）。
#
# 注：本镜像未在含 Docker 的环境中构建验证过（开发机没有 Docker），
# 依赖清单与本机 venv 完全一致，构建失败的排查顺序见 docs/troubleshooting.md 第 9 节。
# 镜像只装运行时依赖：ruff 与 pytest-cov 属于开发期工具（在 requirements-dev.txt），
# 因此容器里跑 `--cov` 会报"no such option"——要覆盖率就在宿主机或 CI 门禁腿跑。

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# 只复制依赖清单，让依赖层在源码变更时保持缓存命中
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY config ./config
COPY core ./core
COPY apis ./apis
COPY flows ./flows
COPY mocks ./mocks
COPY data ./data
COPY tests ./tests
COPY scripts ./scripts
COPY conftest.py pytest.ini ./

# 非 root 运行；Allure 结果写到 /app/report，由使用方挂载取走
RUN useradd --create-home --shell /bin/bash tester && mkdir -p /app/report && chown -R tester:tester /app
USER tester

# 容器内 Mock 由 pytest 自己按 worker 起端口，这里的环境变量只影响 `python -m mocks`
ENV TEST_ENV=mock MOCK_HOST=0.0.0.0 MOCK_PORT=8765

ENTRYPOINT ["python", "-m", "pytest"]
CMD ["-q"]
