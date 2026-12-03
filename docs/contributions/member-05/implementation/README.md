# 成员5：A组功能实现阶段的构建与测试

依据 `SPEC-M5-VERIFY-A-001`，在成员2 ETL和成员4前端候选上提供统一运行入口、真实CLI联验、覆盖率、万条合成容量检查及制品打包。此目录为成员5贡献，不另建一套正式阶段报告，不更改公共业务契约。

## 一条命令

在仓库根目录运行（Python 3.13；Node 18或更新；无额外pip/npm依赖）：

```sh
python3 -B scripts/verify_a.py --output ../soff-a-evidence-new
```

Windows使用同一脚本，把 `python3` 改为本机 `python`。输出目录必须是新路径，旧证据不覆盖。脚本从任意当前目录可调用；日志会记录实际运行的绝对路径和退出码。

输出包含 `verification.json`、`coverage.json`、每阶段原始日志，以及所有检查通过后生成的 `soff-a-candidate.zip`。制品包含前端静态文件、ETL代码与模拟夹具、运行说明和逐文件SHA-256，不含数据库、密钥、构建缓存。前端和ETL尚未连接，不能作为完整系统通过验收的证据。

## 本次实现

- 成员2已有15项测试，记录三个ETL模块行覆盖率
- 成员4已有7项Node纯函数测试
- 新临时数据库的CLI停止/恢复、模拟/真实预览、增量/撤回及重放幂等、错误退出码
- 1万条合成数据导入及明确的真实数据0条
- 前端本地模块与静态资源检查、临时HTTP逐文件读取
- 面向 `a` 的GitHub Actions配置，失败时也上传日志，成功后保留制品

## CodeArts与部署怎么接

在已授权的CodeArts构建环境中准备Python和Node，在源码下载后执行同一脚本（输出用本次构建唯一目录）；把 `verification.json`、`coverage.json` 和ZIP加入制品上传步骤。实际构建环境命令及目录变量由项目负责人在CodeArts配置，本地可执行脚本不等于已经配置了云端流水线。

下载ZIP到新目录，核SHA后解压。前端可用 `python3 -m http.server 4174 --directory frontend` 作本地预览，或交给既有Web服务器托管；它始终是内存模拟模式。ETL应在非公开数据目录运行，按 `etl/README.md` 配置本地数据库。候选制品不包含后端API、认证、ES或自动生产发布脚本；这些缺口不能靠一键脚本补成“部署完成”。

## 证据与下一步

真实执行摘要与环境见 [validation.json](validation.json)，端到端边界及交接见 [handoff.md](handoff.md)。GitHub Actions运行结果须在PR合入/远程触发后另核，不把本机通过写成远程CI已绿。
