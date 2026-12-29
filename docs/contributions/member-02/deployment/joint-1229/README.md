# A 组统一数据测试 · 成员 2

**A 组本地百万条 ETL 通过。** [运行记录](full-a.json)显示 2,001 批全部提交，失败 0、冲突 0。[独立对账](full-a-audit.json)确认原始、有效、规范、公开均为 1,000,069 条，重复 0、模拟 0。输入与公开快照的来源 ID 和类型摘要一致。此次结果覆盖本地 ETL，云端检索与接口性能另测。

## A 组独立复跑

在 A 组根目录运行，输入包解压到仓库外的 `../joint-input`，输出使用新目录。仅需 Python 3.11 以上及 A 组代码。

```powershell
python -B -m scripts.joint_check ../joint-input ../joint-a a
python -B -m scripts.joint_audit ../joint-a ../joint-input ../joint-a
```

## 测试范围

依据 [共同验收基线 v1.3](https://github.com/Amen-ai36/soff/blob/0ea94a0/docs/deliverables/05-implementation/phase-1-joint-baseline.md) 和 [SPEC-SCALE-001](https://github.com/Amen-ai36/soff/blob/0ea94a0/docs/deliverables/02-requirements/SPEC-SCALE-001.md)。本次使用 Windows、Python 3.14.5、本机独立 SQLite 库。A 组为 `63dd485`、规则 `a-etl-2`，B 组为 `e5f8a02`、规则 `b-etl-1`。两组任务在同一台机器上并行，耗时只供复现排查。

## 共同输入

`soff-scale-1m-v1` 是成员 2 提供的候选版，输入规则为 `m2-joint-1`。由成员 7 核对后交成员 1、6 冻结。两组统一登记 [manifest.json](manifest.json) 的 SHA-256 `a77a811388a3db272d31b287abce06470247069e29785edc5abd0e3bed5bee28`。清单列出每个文件的哈希、来源、获取时间、许可依据和允许字段。DBLP 的时间取本地百万库构建时间。

| 来源 | 类型 | 真实记录 | 主要标识 |
| --- | --- | ---: | --- |
| DBLP | 论文 | 1,000,000 | 来源键、DOI |
| NSF | 项目 | 25 | 资助方、项目号 |
| Nobel Prize | 获奖 | 36 | 公告、年份、类别、奖项号 |
| EPO | 专利 | 8 | 局别、公开号与文献种类 |
| 合计 | 四类 | 1,000,069 | 模拟 0 |

原始输入包 `soff-scale-1m-v1.zip` 仅供课程组内受控使用，含四个 JSONL 和两份清单。包 SHA-256 为 `58424431ef9a146a32ed9d11a8956dc82f88e32f7f7876895f97a106d3eb64fd`。原文、人员明细、临时库和压缩包不进 Git。EPO 条目限课程使用，公开快照是本地程序的可见性分类，不授予对外转发许可。

B 组的字段白名单不接受 A 组的 `patent_office` 和 `publication_number`。[派生清单](manifest-b.json) 将两者映射到 B 的 `patent`，允许从日期派生年份和获奖年份，保留原清单摘要与全部输入文件摘要。两组读取完全相同的四个文件。[逐行比对记录](compare.json) 包含两个清单摘要和各来源条数。

## 共同输入兼容性附测

| 规模 | A 组公开快照 | B 组公开快照 | 来源 ID 与类型核对 |
| --- | ---: | ---: | --- |
| 10,000 | [10,000](10k-a.json) | [10,000](10k-b.json) | [相同](10k-audit.json) |
| 100,000 | [100,000](100k-a.json) | [100,000](100k-b.json) | [相同](100k-audit.json) |
| 1,000,069 | [1,000,069](full-a.json) | [1,000,069](full-b.json) | [A 组与原始输入一致](full-a-audit.json)，B 组附测核对总数 |

两档子集均保留全部 69 条非论文记录，按文件顺序补齐论文。[万条](10k-subset.json)和[十万条](100k-subset.json)分别登记摘要。每批 500 条。首批后 A 组停止再恢复，B 组模拟租约中断并重新领取任务。相同请求键返回原任务。[万条重放](replay.json)在独立副本换键再执行，两组各有 10,000 条未变，损坏文件均在读取时被拒绝。

对账时将各自公开快照连接回来源记录，按来源、外部 ID、成果类型排序，检查来源键唯一性并计算 SHA-256。原始文件独立计算相同摘要，三者必须相等。两组内部 work_id 的编码不同。跨组来源对账与每组 RDS/CSS 逐 work_id 验收分别记录。

论文取自[已有 DBLP 百万库](../real-million.md)，已按规范 DOI 筛选，会议论文占比较高。其他三类仅覆盖 69 条，适合检查字段映射，无法代表线上类型比例。该输入未提供作者机构，A 组的 `R-Q-005` 表示作者或机构信息不完整，不能据此验证机构消歧覆盖率。

## 统一冒烟样本的差异

[soff-smoke-v1 实测](smoke.json)按 CSV 逻辑记录计数。两组均读取 8 条，基线所写的 7 条对应 A 组通过校验的记录数。

| 组别 | 读取 | 有效 | 重复 | 隔离 | 转人工 | 公开 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 8 | 7 | 1 | 1 | 0 | 6 |
| B | 8 | 5 | 0 | 2 | 1 | 5 |

- 空标题 `paper-a#3` 在两组都被隔离。
- 模拟专利号 `SIM-001-A1` 被 B 组标为 `INVALID_PATENT_NO`，A 组接受。真实 EPO 样本与此格式不同。
- 同 DOI 论文的标题包含 `&amp;` 和 `&` 两种写法。A 组判重，B 组保留不同标题键，将 `paper-b/b-1` 标为 `TITLE_CONFLICT`。建议成员 7 核对实体解码和模拟专利规则，成员 1、6 明确冒烟预期。测试保留原样本和规则。

## 双组兼容性复跑

在 A 组仓库根目录执行，预先将输入包解压到仓库外的 `../joint-input`。B 组使用 Git 原始 LF 字节，避免 Windows 换行转换影响已登记的冒烟文件摘要。使用全新输出目录，任一命令返回非零时停止。

```powershell
git -c core.autocrlf=false archive --format=zip -o ../joint-b.zip e5f8a02 etl_b docs/contributions/member-07
Expand-Archive ../joint-b.zip ../joint-b
$env:PYTHONPATH = (Resolve-Path ../joint-b).Path
python -B -m scripts.joint_audit ../joint-smoke
python -B -m scripts.joint_check ../joint-input ../joint-run compare
foreach ($n in 10000,100000) {
    $out = "../joint-$n"
    python -B -m scripts.joint_check ../joint-input $out subset $n
    python -B -m scripts.joint_check "$out/input" $out a
    python -B -m scripts.joint_check "$out/input" $out b
    python -B -m scripts.joint_audit $out "$out/input" $out $out
}
python -B -m scripts.joint_check ../joint-10000/input ../joint-10000 replay
python -B -m scripts.joint_check ../joint-input ../joint-run a
python -B -m scripts.joint_check ../joint-input ../joint-run b
python -B -m scripts.joint_audit ../joint-run ../joint-input ../joint-run ../joint-run
```

输入重建命令为 `python -B -m scripts.joint_input <原始百万库> <三类样本所在目录> <新目录>`，再执行 `compare` 生成派生清单并校验。重建要求使用清单对应的原始留档。A 组 `etl.cloud check` 只登记了冒烟样本，规模档直接运行两组原有 Pipeline 和 Scheduler，无需改动部署许可。

回归测试通过 A 组 `python -B scripts/verify_a.py --output ../joint-verify`、`python -B -m unittest discover -s etl/tests`（30 项）、`python -B -m unittest discover -s service/tests`（24 项），以及在 B 组目录下运行的 `python -B -m unittest discover -s etl_b/tests`（247 项）。

本次未将候选数据发布至共享环境。两组冻结同一输入并发布后，仍需分别核对 RDS 与 CSS 的公开 ID 集合，并由成员 5、10 使用同一 100 条查询集、并发 10、预热后 5 分钟的负载执行接口测试。当前结果不用于性能排名。
