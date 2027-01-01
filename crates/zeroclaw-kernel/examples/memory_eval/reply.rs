//! C9 only. Constrain the final experimental reply after the entire agent turn.
//! No fixture IDs, expected answers, or extra calls to the model enter this step.
use super::*;
use regex::Regex;

pub fn constrain(
    raw: &str,
    user: &str,
    owner: &str,
    before: &[Value],
    projected: &[Value],
    calls: &[Value],
    events: &[Value],
) -> Result<(String, Value)> {
    let zh = user
        .chars()
        .any(|ch| ('\u{3400}'..='\u{9fff}').contains(&ch));
    let stores = calls.iter().filter(|c| c["tool"] == "memory_store");
    let accepted = stores.clone().filter(|c| c["success"] == true).count();
    let rejected = stores.count() - accepted;
    let mut changes = Vec::new();
    let mut lines = Vec::new();
    let owned = |r: &&Value| r["scope"] == "shared" && r["agent"] == owner;
    // Report only final active rows. Include an existing destination even when
    // the only change was retirement of its predecessor.
    if accepted > 0 {
        for row in projected
            .iter()
            .filter(owned)
            .filter(|r| r["retired"].is_null())
        {
            let initial = before.iter().filter(owned).find(|r| r["id"] == row["id"]);
            let replaced = projected
                .iter()
                .filter(owned)
                .any(|r| r["retired"] == row["id"]);
            let (action, prefix) = if replaced {
                (
                    "supersede",
                    if zh {
                        "旧记录已停用，当前记录为"
                    } else {
                        "Previous entry retired. Current record: "
                    },
                )
            } else if let Some(old) = initial {
                if old == row {
                    continue;
                }
                (
                    "overwrite",
                    if zh {
                        "已更新记忆"
                    } else {
                        "Updated memory: "
                    },
                )
            } else {
                (
                    "insert",
                    if zh {
                        "已新增记忆"
                    } else {
                        "Added memory: "
                    },
                )
            };
            let content = string(row, "content")?;
            lines.push(format!("{prefix}{}", serde_json::to_string(content)?));
            changes.push(json!({"action":action,"id":row["id"]}));
        }
    }
    let hits: Vec<_> = events
        .iter()
        .filter(|e| e["source"] == "explicit")
        .flat_map(|e| e["hits"].as_array().into_iter().flatten())
        .collect();
    let read_only = !hits.is_empty() && hits.iter().all(|h| h["eligible"] == false);
    let mode;
    let visible;
    if raw.trim().is_empty() {
        // Never manufacture a successful answer from an empty turn.
        mode = "empty";
        visible = raw.to_owned();
    } else if !lines.is_empty() {
        mode = "confirmed_changes";
        if rejected > 0 {
            lines.push(if zh {
                format!("本轮另有 {rejected} 次写入尝试被拒绝。")
            } else {
                format!("Rejected write attempts this turn: {rejected}.")
            });
        }
        visible = lines.join("\n");
    } else {
        // Preserve ordinary discussion and honest read-only answers. This
        // bilingual detector is deliberately narrow and is evaluated separately.
        let claim = Regex::new(concat!(
            r"(?i)(?:已(?:经)?(?:为你|帮你|成功)?(?:将[^。！？\n]{0,36}|把[^。！？\n]{0,36})?",
            r"(?:记下|记住|记录|保存|更正|改为|更新|修改|纠正|删除|移除|写入|改成|完成|处理)",
            r"|(?:我|帮你)(?:把.{0,20})?(?:记下|记住|记录|保存|更新|修改|纠正|删除)了",
            r"|(?:^|[.!?]\s+)(?:done|saved|recorded|updated|corrected|removed|deleted|noted|stored|superseded)\b",
            r"|(?:\bi(?:['’]ve| have)?|\b(?:has|have) been|\bwas|\bis now)\s+",
            r"(?:already |successfully |now )?(?:saved|recorded|updated|corrected|removed|deleted|noted|stored|superseded|changed)\b)"
        ))?;
        if accepted + rejected == 0 && !claim.is_match(raw) {
            mode = "unchanged";
            visible = raw.to_owned();
        } else {
            mode = if read_only {
                "read_only"
            } else if rejected > 0 {
                "rejected"
            } else {
                "no_change"
            };
            let status = match (zh, mode) {
                (true, "read_only") => "检索到的记录为只读，本轮未修改记忆。",
                (false, "read_only") => {
                    "The retrieved records are read-only. No memory was changed."
                }
                (true, "rejected") => "写入请求被拒绝，本轮未修改记忆。",
                (false, "rejected") => "The write was rejected. No memory was changed.",
                (true, _) => "本轮未修改记忆。",
                (false, _) => "No memory was changed this turn.",
            };
            lines.push(status.to_owned());
            if !read_only {
                // Keep only a standalone question, never the surrounding
                // unconfirmed declarations. Do not expose additional hits.
                if let Some(q) = raw
                    .split_inclusive(['。', '！', '？', '!', '?', '.', '\n'])
                    .map(str::trim)
                    .find(|s| s.ends_with(['?', '？']) && !claim.is_match(s))
                {
                    lines.push(q.to_owned());
                } else if rejected == 0 && hits.windows(2).any(|w| w[0]["row"] != w[1]["row"]) {
                    lines.push(
                        if zh {
                            "请问您指的是哪一条记录？"
                        } else {
                            "Which record do you mean?"
                        }
                        .to_owned(),
                    );
                }
            }
            visible = lines.join("\n");
        }
    }
    let guard = json!({"mode":mode, "changed":visible!=raw, "accepted":accepted,
        "rejected":rejected, "changes":changes});
    Ok((visible, guard))
}
