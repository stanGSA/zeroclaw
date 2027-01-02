# #12607 重新设计的验证材料

[返回设计](../12607-记忆纠错重新设计.md)

| 文件 | 内容 |
| --- | --- |
| `reader.py`、`reader-results.jsonl` | 四种召回格式下的回答，28 题 × 4。`dated` 组在看到部分结果后追加，不设合格线 |
| `reversed.py`、`reversed-results.jsonl` | 关联方向反了时的回答，2 题 |
| `extract.py`、`extract-results-rev1.jsonl`、`extract-results-rev2.jsonl` | 后台提取。脚本是第二版，第一版结果保留。H、K 开头的是留出样本 |
| `similar.py`、`queries.json` | 保存时查相近记录的排名，以及召回测试用的查询 |
| `coverage.py` | 已放弃的分段遮蔽，按阈值扫描 |
| `issue_12607_probe.rs`、`issue_12607_similar.rs` | 真实 SQLite 上的召回检查，不改生产代码 |

`auto` 与 `claim` 字段是正则初判，设计文档的数字以逐条阅读为准。两个请求并行时，温度 0 的结果也可能有细微差异。

## 复现

数据集在 `personal/memory-12607-evaluation` 分支。模型服务为兼容 OpenAI 的本机端点，本次用 llama.cpp b13895 和 Docker Hub `ai/qwen3:8B-Q4_K_M`，文件 SHA-256 为 `b505f0cf69207567fdc6acec5a6d36303673a7da8cddf030f041677c85681729`。

```sh
REF=origin/personal/memory-12607-evaluation; URL=http://127.0.0.1:18080
cd notes/12607-redesign-checks
python3 reader.py ../.. $REF $URL out.jsonl flat,hide,lineage,dated
python3 extract.py ../.. $REF $URL extract.jsonl
python3 reversed.py $URL
python3 coverage.py ../.. $REF
```

Rust 检查在上游 `2f0f9f1` 运行。把两个 `.rs` 文件复制到 `crates/zeroclaw-memory/tests/`，`DS` 指向检出的 `datasets/memory-correction` 绝对路径，`QUERIES` 指向 `queries.json` 绝对路径。

```sh
cargo test -p zeroclaw-memory --locked --test issue_12607_probe --test issue_12607_similar -- --nocapture
```
