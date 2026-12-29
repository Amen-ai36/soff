# 学术成果分享平台 · 联合答辩候选材料

**12 月 29 日进度**　A 组已验证公网 DBLP 只读查询。B 组已在本机接通真实前后端，并用模拟数据演练认领和审核。统一的百万条真实数据尚待冻结，B 组新版本云端验收、正式部署和签字均待完成。

## 现场使用

1. 下载 [答辩 PPT](学术成果分享平台-答辩稿.pptx) 和 [七步离线演示](离线演示.html)。在 GitHub 文件页点下载原文件，演示用浏览器打开。左右键翻页，单击图片放大。此页是同一次本机联调的截图回放，使用四条模拟成果、申请人和审核员两个测试账号。
2. 按 [六分钟讲稿、常见问题和双模型对比](04-双模型对比与答辩讲稿.md) 排练。十页 PPT 均带备注，已复核渲染及结构，答辩机上的字体和放映效果仍需现场确认。
3. 建议先演示 A 组公网 DBLP 只读查询，再说明环境切换，展示 B 组本机回放。最终主版本、模块迁移范围及正式材料由成员 1、6 审定。详见[十人分工和迁移清单](01-版本选择与分工.md)。

## 测试结论

| 证据 | 已确认 | 保留事项 |
|---|---|---|
| [联合测试报告](02-联合测试报告.md)和[回归数据](evidence/regression.json) | 本机 A 组 98 项、B 组候选 525 项，共 623 项自动测试通过 | 浏览器演练另列，解压复测的 345 项已包含在合计中 |
| [公网检查](evidence/public-https.json) | 选择 DBLP 后检索、统计同版 100 万条 | 本次检查的演示入口三条 B 专用接口均为 404，未验证独立 B 站点 |
| [样本对账](evidence/comparison.json)和[成员 7 最新交接](../../member-07/joint-data-verification-20261229.md) | 两份候选清单已核对，共 1,000,069 条四类数据 | 需要成员 2 受控交接原始输入，成员 7 生成同批活动库，随后在新库逐 ID 验证 |
| [本机限流](evidence/default/summary.json)和[临时容量测试](evidence/capacity/summary.json) | 百万模拟数据，临时提高本机单来源限额后 5 分钟 15,438 次全成功。两轮 30 并发均成功 | 默认限额下持续测试未通过，正式参数未更改，仍需同条件云端复测 |
| [浏览器记录](evidence/browser-candidate/checks.txt)和[本机恢复](evidence/browser-candidate/restore.json) | 备份恢复到独立库后，9 张业务表共 17 行一致 | 旧版 Crossref 1,006,537 条的 159 个分片已归档，OBS 回读仍返回 403，待授权恢复 |

## 技术交接

- B 组代码已按原路径纳入本分支。见[后端与云端配置](../../../../backend_b/CLOUD.md)、[检查脚本](../../../../scripts/)、[部署配置](../../../../ops/)和[部署与恢复手册](03-部署与恢复.md)。自动化检查只做测试、构建与归档，运行结果见 [GitHub Actions](https://github.com/Amen-ai36/soff/actions?query=branch%3Ab)。
- [A 组补充构建补丁](sources/a-5899227.patch)供成员 5 在 A 组基准 5899227 复核。A 组实现仍在 a 分支。原始数据、活动库、运行凭据和重复源码压缩包未放入此目录。
- [100 条候选查询](joint/queries-candidate.json)须校准预期结果并由成员 1、6 确认。[小样本对账](joint/audit_pair.py)的运行方式见手册。当前目录的 SHA256SUMS.txt 用于核对除清单自身外的材料。[打包复核记录](evidence/packaging.json)对应本次本地离线包，其构建配置随后针对执行机的回环地址检查做了调整。
- 演讲者备注沿用本机材料路径。第 6、8 页的 candidate-b/ 代表本分支仓库根目录，第 7 页的逐请求记录见 [evidence/a-https-1229.csv](evidence/a-https-1229.csv)。A 组证据按 [5899227](https://github.com/Amen-ai36/soff/tree/5899227e66bc8f094920bd6d3adc7814d74f63ce) 查阅，公共基线见 [0ea94a0](https://github.com/Amen-ai36/soff/tree/0ea94a04ce6dbd1ae444d823eacee5689b6e9cb9/docs/deliverables/05-implementation)。
