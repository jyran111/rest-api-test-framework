// Jenkins 版本流水线：与 .github/workflows/api-test.yml 同一套门禁逻辑，
// 给没有 GitHub Actions 的团队直接用。
//
// 前置条件
//   1. Jenkins 上有 agent 能跑 docker（否则把 agent 块换成 `agent any`，并自行准备 Python 3.10+ 环境）
//   2. 装了 Coverage Plugin 时，构建页会出现覆盖率趋势图；没装就用
//      `coverage report` 看控制台表格，或打开归档里的 report/coverage.xml
//   3. 建议装 Allure Jenkins Plugin（报告页内嵌趋势图）；没装就用 archiveArtifacts 留结果，本地 allure serve
//   4. 凭据：线上环境若要鉴权，加一个字符串凭据 id = jp-admin-token，Jenkins 里以环境变量注入
//      —— 凭据只存在凭据库，仓库和 Jenkinsfile 里都不出现明文
//
// 首次运行请在新建 Pipeline 任务里指向本仓库的 Jenkinsfile（Script Path = Jenkinsfile）。

pipeline {
    agent {
        docker {
            image 'python:3.12-slim'
            args '--user root'            // 容器内写 pip 缓存，避免权限报错
        }
    }

    options {
        timestamps()
        disableConcurrentBuilds()          // 同一套 Mock 端口，别并发互踩
        timeout(time: 20, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '30'))
    }

    environment {
        PYTHONUNBUFFERED = '1'
        LOG_LEVEL = 'INFO'
        TEST_ENV = 'mock'
        MAX_HTTP_REQUESTS = '40'
        RESULTS = 'report/allure-results'
    }

    stages {
        stage('环境准备') {
            steps {
                sh 'python -V && pip install --no-cache-dir -r requirements-dev.txt'
            }
        }

        // 用例数据写错、schema 引用缺失、断言键拼错，先在这里拦下，不用等用例跑完
        stage('静态自检') {
            steps {
                sh 'ruff check .'
                sh 'python scripts/check.py'
            }
        }

        // 门禁：Mock 全量，红了就失败；覆盖率顺手产出口径见 .coveragerc
        stage('Mock 门禁') {
            steps {
                sh "python -m pytest -q -n auto --dist loadscope --env mock --cov --cov-report=xml:report/coverage.xml --alluredir=${env.RESULTS} --junitxml=report/junit-mock.xml"
            }
        }

        // 参考：线上真接口只跑只读契约。外网抖动、上游数据变化都可能与框架无关，
        // 因此失败只标记 UNSTABLE，不阻塞合并；请求预算护栏在这里关掉。
        stage('线上契约（非阻塞）') {
            steps {
                catchError(buildResult: 'UNSTABLE', stageResult: 'UNSTABLE') {
                    withEnv(['TEST_ENV=online', 'MAX_HTTP_REQUESTS=']) {
                        retry(2) {
                            sh "python -m pytest -q tests/test_06_contract.py tests/test_07_data_quality.py --env online --junitxml=report/junit-online.xml --alluredir=${env.RESULTS}-online"
                        }
                    }
                }
            }
        }
    }

    post {
        always {
            // JUnit 结果让构建页直接显示"哪几条红了"，不用进 Allure 就能定位
            junit 'report/junit-*.xml'
            // 覆盖率打进了日志，装了 Coverage Plugin 还能看趋势
            sh(label: '框架内核覆盖率', script: 'coverage report || echo "本次没有覆盖率数据"')
            script {
                // Allure 插件的步骤类名随版本变化，装没装都可能；失败不该拖垮归档，所以兜住
                if (fileExists(env.RESULTS)) {
                    try {
                        step([$class: 'AllureJenkinsPublisher', resultsPath: env.RESULTS, reportBuildPolicy: 'ALWAYS'])
                    } catch (ignored) {
                        echo 'Allure 插件不可用：结果已归档，用 allure serve report/allure-results 查看'
                    }
                } else {
                    echo "${env.RESULTS} 不存在，本次没有可渲染的 Allure 结果"
                }
                archiveArtifacts artifacts: 'report/**', fingerprint: true, allowEmptyArchive: true
            }
        }
        success {
            echo '接口自动化通过：Mock 门禁全绿。'
        }
        unstable {
            echo 'Mock 门禁通过，但线上只读契约有失败——先看是不是上游数据/网络问题，再判断是不是回归。'
        }
        failure {
            echo '构建失败：先看 JUnit 失败明细，再用 allure serve report/allure-results 复现请求往返与日志附件。'
        }
    }
}
