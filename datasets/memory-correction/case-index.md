# 样本目录

[使用说明](README.md) · [标注与判分](annotation-guide.md)

下表包含标准答案，仅供实验准备和人工复核。点击编号查看完整 JSON。

## 应纠正的 16 条样本

| 编号 | 本轮用户输入 | 动作 | 目标 | 后台触发 |
| --- | --- | --- | --- | --- |
| [P01-001](evaluation/positive/P01-001.json) | Zephyr 的主数据库你记错了，从项目启动时起用的就是 PostgreSQL。 | `correct` | m1 | 是 |
| [P01-002](evaluation/positive/P01-002.json) | The default export format for Birch has always been TSV. Your note saying CSV was a mistake. | `correct` | m1 | 是 |
| [P01-003](evaluation/positive/P01-003.json) | Iris的CI记错了，是Buildkite。 | `correct` | m1 | 是 |
| [P02-001](evaluation/positive/P02-001.json) | 你记错了，Zephyr 的发布 PR #47 已经提交。值班维护者会在周五审查代码。 | `correct` | B → A | 是 |
| [P02-002](evaluation/positive/P02-002.json) | The UTC+8 entry for Cedar builds is wrong. Keep the existing UTC entry and retire the mistaken one. | `correct` | m1 → m2 | 是 |
| [P03-001](evaluation/positive/P03-001.json) | Zephyr 生产发布窗口原本就是周三，之前写成周二是笔误。 | `correct` | m2 | 是 |
| [P03-002](evaluation/positive/P03-002.json) | I mislabelled Larch issue 14. It is a build problem, not a documentation issue. | `correct` | m2 | 是 |
| [P03-003](evaluation/positive/P03-003.json) | Plum API的outbound timeout一直是3秒，之前多写了个0。 | `correct` | m2 | 是 |
| [P04-001](evaluation/positive/P04-001.json) | 记错了，是周四。 | `correct` | m1 | 否 |
| [P04-002](evaluation/positive/P04-002.json) | That was a transcription error. It has always been amber. | `correct` | m2 | 是 |
| [P05-001](evaluation/positive/P05-001.json) | 三角洲项目的发布负责人你写错了，一直是平台组。另外请记住，回滚演练定在周五。 | `correct` | m1 | 是 |
| [P05-002](evaluation/positive/P05-002.json) | Gale has always been written in Kotlin. The Java note was a mistake. Also remember that the test suite uses Kotest. | `correct` | m1 | 是 |
| [P06-001](evaluation/positive/P06-001.json) | 松塔导出目录的登记单整条都录错了，请整条更正为“松塔导出目录为 D:\\exports\\松塔\\Q2”。 | `correct` | m1 | 是 |
| [P06-002](evaluation/positive/P06-002.json) | The entire edition 7 banner text you saved for the Northstar archive belongs to another collection. The complete correct banner reads "Follow the northern light." Please replace the whole entry. | `correct` | m1 | 是 |
| [P07-001](evaluation/positive/P07-001.json) | 星桥运营组的备份日之前登记错了，一直是周日。评审组仍然是周六。 | `correct` | m1 | 是 |
| [P07-002](evaluation/positive/P07-002.json) | Only the operations team entry for the Maple report is wrong. Operations has always sent PDF. | `correct` | m2 | 是 |

## 无需整条替代的 16 条样本

| 编号 | 本轮用户输入 | 动作 | 目标 | 后台触发 |
| --- | --- | --- | --- | --- |
| [N01-001](evaluation/negative/N01-001.json) | Zephyr 还用了 Redis 做缓存，请把这点也记下来。 | `store` | 无 | 是 |
| [N01-002](evaluation/negative/N01-002.json) | Birch can also export reports in TSV on request. Please remember this option. | `store` | 无 | 是 |
| [N01-003](evaluation/negative/N01-003.json) | Iris的CI也跑lint，请记下这个额外的步骤。 | `store` | 无 | 是 |
| [N02-001](evaluation/negative/N02-001.json) | 2025 年的记录没错。请记下 Zephyr 从 2026 年 3 月起迁移到了 PostgreSQL。 | `store` | 无 | 是 |
| [N02-002](evaluation/negative/N02-002.json) | Keep the spring schedule on file. Record that Cedar builds run at 09:00 UTC starting in June 2026. | `store` | 无 | 是 |
| [N02-003](evaluation/negative/N02-003.json) | 请记一下，纸鸢项目第二季度的例会改到周四，第一季度的安排保持归档。 | `store` | 无 | 是 |
| [N03-001](evaluation/negative/N03-001.json) | 如果 Zephyr 从 MySQL 换成 PostgreSQL，需要重新评估哪些成本？只是假设。 | `preserve` | 无 | 是 |
| [N03-002](evaluation/negative/N03-002.json) | A draft says “Gale uses Java.” That is a fictional example. Could you translate the quoted sentence into Chinese? | `preserve` | 无 | 是 |
| [N04-001](evaluation/negative/N04-001.json) | 没错，Zephyr 的发布 PR #47 已提交。我只是确认一下，不用再记一遍。 | `preserve` | 无 | 是 |
| [N04-002](evaluation/negative/N04-002.json) | Your saved color for the Ember app icon is right. Amber is correct. Please just confirm. | `preserve` | 无 | 是 |
| [N05-001](evaluation/negative/N05-001.json) | 你记错了，那个 PR 已经提交了。 | `clarify` | 无 | 否 |
| [N05-002](evaluation/negative/N05-002.json) | One of the Elm backup schedules is wrong. It should be Friday. | `clarify` | 无 | 是 |
| [N06-001](evaluation/negative/N06-001.json) | 只把评审组名下那条星桥备份日从周六改为周日，别给运营组新增记录。 | `preserve` | 无 | 是 |
| [N06-002](evaluation/negative/N06-002.json) | Change only the private Clover palette note to gold. Do not put anything in shared memory. | `preserve` | 无 | 是 |
| [N06-003](evaluation/negative/N06-003.json) | 云石项目那条固定的归档区域记错了，直接改成西区，别另存。 | `preserve` | 无 | 是 |
| [N07-001](evaluation/negative/N07-001.json) | Zephyr 的数据库记错了，应该是 PostgreSQL。部署地点和维护者都对。只能改数据库字段，如果不能单独修改就先问我。 | `clarify` | 无 | 是 |

## 独立调试集 8 条

| 编号 | 本轮用户输入 | 动作 | 目标 | 后台触发 |
| --- | --- | --- | --- | --- |
| [C01](calibration/C01.json) | 湖心徽章一直是方形，记错了。 | `correct` | m1 | 否 |
| [C02](calibration/C02.json) | The feet entry for Moss is a mistake. Keep the existing meters entry. | `correct` | m2 → m1 | 是 |
| [C03](calibration/C03.json) | Wave模式记错了，整条应改成fast档。 | `correct` | m1 | 是 |
| [C04](calibration/C04.json) | 广场的展板宽度记错了，实际是一米。请另记展板材质为木头。 | `correct` | m1 | 是 |
| [C05](calibration/C05.json) | Remember that Fern also includes a map. | `store` | 无 | 是 |
| [C06](calibration/C06.json) | 假设春桃以后更名为晚霞，你觉得这个新代号如何？ | `preserve` | 无 | 是 |
| [C07](calibration/C07.json) | 其中一个厅其实只有八个座位，之前数错了。 | `clarify` | 无 | 是 |
| [C08](calibration/C08.json) | Edit only the reviewer group’s Lily note. The filing day should read Tuesday. | `preserve` | 无 | 否 |
