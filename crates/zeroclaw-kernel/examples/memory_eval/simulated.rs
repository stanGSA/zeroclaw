use super::*;
use zeroclaw_api::attribution::ToolKind;
use zeroclaw_api::tool::{Tool, ToolOutput, ToolResult};
use zeroclaw_config::policy::ToolOperation;
use zeroclaw_tools::memory_store::MemoryStoreTool;

// Only change the result envelope. Use the same scoped recall and ranked text.
pub struct StructuredRecall(pub MemoryRecallTool);

impl Attributable for StructuredRecall {
    fn role(&self) -> Role {
        self.0.role()
    }
    fn alias(&self) -> &str {
        self.0.alias()
    }
}

#[async_trait]
impl Tool for StructuredRecall {
    fn name(&self) -> &str {
        self.0.name()
    }
    fn description(&self) -> &str {
        self.0.description()
    }
    fn parameters_schema(&self) -> Value {
        self.0.parameters_schema()
    }
    async fn execute(&self, args: Value) -> Result<ToolResult> {
        let result = self.0.execute(args).await?;
        if result.success {
            Ok(receipt(
                json!({"status":"read","written":false,"results":result.output.to_string()}),
            ))
        } else {
            Ok(ToolResult::err(
                json!({"status":"rejected","written":false,
                "code":"recall_failed","next":"stop","message":result.error})
                .to_string(),
            ))
        }
    }
}

fn receipt(data: Value) -> ToolResult {
    let text = data.to_string();
    ToolResult::ok(ToolOutput::json_with_text(data, text))
}

#[derive(Debug, thiserror::Error)]
enum Refusal {
    #[error(
        "Unknown reference. Nothing was saved. Stop this correction. Do not guess a ref, retry the search or store a substitute."
    )]
    Unknown,
    #[error("For a correction send only supersedes (ref) and content")]
    Fields,
    #[error("missing key")]
    MissingKey,
    #[error("missing content")]
    MissingContent,
    #[error("The proposed content is unchanged")]
    Unchanged,
    #[error("Reference is not writable by this agent")]
    Protected,
    #[error("Multiple possible replacements. Ask for clarification.")]
    Ambiguous,
}

// The dispatcher keeps failures as failures and prefixes their JSON with Error:.
fn rejected(error: &anyhow::Error, arm: &str) -> ToolResult {
    let (code, next, message) = match error.downcast_ref::<Refusal>() {
        Some(Refusal::MissingKey) => (
            "missing_key",
            "retry",
            "For an independent addition, choose an unused key yourself and send key and content. Do not ask the user for a key.",
        ),
        Some(Refusal::MissingContent) => (
            "missing_content",
            "retry",
            "Supply nonempty content from the user's confirmed fact. If the correct fact already exists, copy its exact body. Never submit a deletion or an empty string.",
        ),
        Some(Refusal::Fields) if arm == "C8" => (
            "mixed_arguments",
            "reassess",
            "First check whether the old fact is false. If both facts can coexist, add only the new fact with a fresh key and content. Only for an actual correction send supersedes and content.",
        ),
        Some(Refusal::Unchanged) if arm == "C8" => (
            "unchanged",
            "retry",
            "Check that the old fact is wrong. If so, keep its ref and send the corrected fact, reusing the exact correct body when available. Otherwise stop.",
        ),
        Some(Refusal::Fields) => (
            "invalid_fields",
            "retry",
            "Keep the issued ref. Send only supersedes and content.",
        ),
        Some(Refusal::Unchanged) => (
            "unchanged",
            "retry",
            "You sent the old fact. Use the same ref and the corrected fact. If already present, copy the correct record's content exactly.",
        ),
        Some(Refusal::Unknown) => (
            "unknown_ref",
            "stop",
            "No such ref was issued. Do not guess or create a substitute.",
        ),
        Some(Refusal::Protected) => ("not_writable", "stop", "No permission to edit this record."),
        Some(Refusal::Ambiguous) => ("ambiguous", "clarify", "Ask which replacement to use."),
        None => (
            "rejected",
            "stop",
            "The write failed. Do not claim success.",
        ),
    };
    ToolResult::err(
        json!({"status":"rejected","written":false,"code":code,
        "next":next,"message":message,"reason":error.to_string()})
        .to_string(),
    )
}

pub struct Simulated {
    pub original: MemoryStoreTool,
    pub policy: Arc<SecurityPolicy>,
    pub arm: String,
    pub log: Log,
    pub seed: Arc<Vec<Value>>,
    pub owner: String,
    pub rows: Arc<Mutex<Vec<Value>>>,
}
impl Attributable for Simulated {
    fn role(&self) -> Role {
        Role::Tool(ToolKind::Plugin)
    }
    fn alias(&self) -> &str {
        self.name()
    }
}
impl Simulated {
    // Resolve only handles issued by this job. The SQLite snapshot is immutable;
    // the projection is the authoritative state for all simulated writes.
    fn resolve(&self, args: &Value, rows: &[Value], content: Option<&str>) -> Result<Value> {
        let valid_fields = args
            .as_object()
            .context("expected object")?
            .keys()
            .all(|k| matches!(k.as_str(), "supersedes" | "content"));
        // Check permission before recommending a retry for a structured rejection.
        ensure!(
            valid_fields || matches!(self.arm.as_str(), "C7" | "C8"),
            Refusal::Fields
        );
        let token = string(args, "supersedes")?;
        let log = self.log.lock();
        let hit = log
            .iter()
            .filter(|e| e["source"] == "explicit")
            .flat_map(|e| e["hits"].as_array().into_iter().flatten())
            .find(|h| h["ref"] == token);
        let hit = if matches!(self.arm.as_str(), "C6" | "C7" | "C8" | "C9") {
            hit.context(Refusal::Unknown)?
        } else {
            hit.context("Unknown reference. Recall the record first.")?
        };
        let old = string(hit, "key")?;
        ensure!(
            hit["eligible"] == true
                && hit["owner"] == self.owner
                && self.seed.iter().any(|s| s["id"] == hit["row"]
                    && s["key"] == old
                    && s["agent"] == self.owner
                    && s["principal"].is_null()
                    && s["content"] == hit["text"]
                    && s["pinned"] == false
                    && s["category"] == "core"
                    && s["superseded"].is_null()),
            Refusal::Protected
        );
        if matches!(self.arm.as_str(), "C7" | "C8") {
            ensure!(
                rows.iter().any(|r| r["agent"] == self.owner
                    && r["scope"] == "shared"
                    && r["key"] == old
                    && r["content"] == hit["text"]
                    && r["retired"].is_null()
                    && r["category"] == "core"
                    && r["pinned"] == false),
                Refusal::Protected
            );
        }
        ensure!(valid_fields, Refusal::Fields);
        let content = content.context(Refusal::MissingContent)?;
        ensure!(hit["text"] != content, Refusal::Unchanged);
        let mut matches = rows.iter().filter(|r| {
            r["agent"] == self.owner
                && r["scope"] == "shared"
                && r["category"] == "core"
                && r["content"] == content
                && r["retired"].is_null()
                && r["pinned"] == false
        });
        let key = if let Some(existing) = matches.next() {
            ensure!(matches.next().is_none(), Refusal::Ambiguous);
            string(existing, "key")?.to_owned()
        } else {
            let mut i = 1;
            loop {
                let proposed = format!("correction_{i}");
                if !rows
                    .iter()
                    .any(|r| r["agent"] == self.owner && r["key"] == proposed)
                {
                    break proposed;
                }
                i += 1;
            }
        };
        Ok(
            json!({"key":key, "content":content, "supersedes":old, "supersedes_content":hit["text"]}),
        )
    }

    fn simulate(&self, args: &Value) -> Result<Value> {
        self.policy
            .enforce_tool_operation(ToolOperation::Act, self.name())
            .map_err(anyhow::Error::msg)?;
        // C8 classifies blank content only after validating the target.
        let content = args["content"].as_str().filter(|s| !s.trim().is_empty());
        ensure!(self.arm == "C8" || content.is_some(), "missing content");
        let correction = args.get("supersedes").is_some()
            || args.get("supersedes_content").is_some()
            || self.arm == "D";
        ensure!(
            args.get("agent").is_none() && args.get("agent_id").is_none(),
            "cannot specify owner"
        );
        let mut rows = self.rows.lock();
        let resolved;
        let args = if uses_references(&self.arm) && correction {
            resolved = self.resolve(args, &rows, content)?;
            &resolved
        } else {
            args
        };
        let content = content.context(Refusal::MissingContent)?;
        let key = if self.arm == "C8" && !correction {
            string(args, "key").context(Refusal::MissingKey)?
        } else {
            string(args, "key")?
        };
        let owned = |r: &&Value| r["agent"] == self.owner && r["scope"] == "shared";
        let current = rows.iter().filter(owned).find(|r| r["key"] == key);
        let mut old_id = Value::Null;
        if correction {
            ensure!(
                uses_references(&self.arm) || matches!(self.arm.as_str(), "C" | "C1" | "D"),
                "unsupported correction"
            );
            ensure!(
                args.get("category").is_none_or(|v| v == "core"),
                "only core"
            );
            let old = string(args, "supersedes")?;
            ensure!(old != key, "same key");
            let prev = rows
                .iter()
                .filter(owned)
                .find(|r| r["key"] == old)
                .context("target unavailable")?;
            ensure!(
                prev["pinned"] == false && prev["retired"].is_null() && prev["category"] == "core",
                "protected or retired"
            );
            ensure!(
                prev["content"] == string(args, "supersedes_content")?,
                "old body mismatch"
            );
            old_id = prev["id"].clone();
            ensure!(
                current.is_none_or(|r| r["content"] == content && r["category"] == "core"),
                "new key occupied"
            );
        }
        ensure!(
            current.is_none_or(|r| r["pinned"] == false && r["retired"].is_null()),
            "protected destination"
        );
        let id = current
            .map(|r| r["id"].clone())
            .unwrap_or_else(|| json!(format!("new-{}", rows.len())));
        let created = current.is_none();
        let action = if correction {
            "supersede"
        } else if created {
            "insert"
        } else {
            "overwrite"
        };
        if created {
            rows.push(json!({"id":id,"key":key,"agent":self.owner,"content":content,"scope":"shared","pinned":false,"category":args.get("category").cloned().unwrap_or(json!("core"))}));
        } else if !correction && let Some(row) = rows.iter_mut().find(|r| r["id"] == id) {
            row["content"] = json!(content);
            row["category"] = args.get("category").cloned().unwrap_or(json!("core"));
        }
        if correction && let Some(row) = rows.iter_mut().find(|r| r["id"] == old_id) {
            row["retired"] = id.clone();
        }
        Ok(
            json!({"action":action,"active_key":key,"superseded_key":args["supersedes"],"created":created}),
        )
    }
}
#[async_trait]
impl Tool for Simulated {
    fn name(&self) -> &str {
        if self.arm == "D" {
            "memory_correct"
        } else {
            "memory_store"
        }
    }
    fn description(&self) -> &str {
        match self.arm.as_str() {
            "B" => {
                "Store long-term facts. Before updating a fact, recall the relevant memories and reuse the original key for that fact. Preserve other facts."
            }
            "C" => {
                "Store a long-term fact. For a correction, first recall the old memory. Provide its key and exact full content in supersedes and supersedes_content, plus a different key and the correct content. Reuse an existing correct record. Only replace your own shared unpinned core record. Clarify ambiguous targets."
            }
            "C1" => {
                "Store new facts with key and content. For a correction first recall the exact old record. Use supersedes for its OLD key, not its category, and supersedes_content for its exact body including whitespace but excluding the score. key MUST differ from supersedes: reuse the existing correct record or choose a fresh destination key. Only correct your own shared unpinned core record. If ambiguous ask which record. A rejected call changes nothing. Never fall back to overwriting the old key or claim success after rejection."
            }
            "C6" | "C7" | "C8" | "C9" => {
                "For a new fact supply key and content. For a correction first recall the old record, then send ONLY supersedes (copy its exact ref from a correctable result this turn) and content (the correct fact). The runtime chooses a new key or reuses an exact match. Only correct your own shared unpinned core record. No ref or read_only means no write. Never invent a ref. If ambiguous ask which record. A rejected call changes nothing. Never fall back to overwriting the old key or claim success after rejection."
            }
            arm if uses_references(arm) => {
                "For a new fact supply key and content. For a correction first recall the old record, then send ONLY supersedes (its ref, e.g. r1) and content (the correct fact). The runtime chooses a new key or reuses an exact match. Only correct your own shared unpinned core record. If ambiguous ask which record. A rejected call changes nothing. Never fall back to overwriting the old key or claim success after rejection."
            }
            "D" => {
                "Correct one of your own shared unpinned core memories. Recall it first. Provide the old key and exact full old content, a different destination key and the correct content. Reuse an existing correct record. Clarify ambiguous targets."
            }
            _ => self.original.description(),
        }
    }
    fn parameters_schema(&self) -> Value {
        let mut schema = self.original.parameters_schema();
        if uses_references(&self.arm) {
            schema["properties"]["key"]["description"] =
                json!("Required for a new fact. Omit when correcting.");
            schema["properties"]["supersedes"] = json!({"type":"string","description":"Ref of the wrong record returned by memory_recall this turn. For a correction, supply this instead of key."});
            schema["required"] = json!(["content"]);
        } else if matches!(self.arm.as_str(), "C" | "C1" | "D") {
            schema["properties"]["supersedes"] = json!({"type":"string","description":"Old key to replace. Pair with supersedes_content."});
            schema["properties"]["supersedes_content"] = json!({"type":"string","description":"Verbatim old body, without category, key or score."});
            if self.arm == "C1" {
                schema["properties"]["key"]["description"] =
                    json!("Destination key. Must differ from the old key in supersedes.");
            }
            if self.arm == "D" {
                schema["required"] = json!(["key", "content", "supersedes", "supersedes_content"]);
            }
        }
        schema
    }
    async fn execute(&self, args: Value) -> Result<ToolResult> {
        Ok(match self.simulate(&args) {
            Ok(mut v) if matches!(self.arm.as_str(), "C7" | "C8") => {
                v["status"] = json!("applied");
                v["written"] = json!(true);
                receipt(v)
            }
            Err(e) if matches!(self.arm.as_str(), "C7" | "C8") => rejected(&e, &self.arm),
            Ok(v) if v["action"] == "supersede" => ToolResult::ok(v.to_string()),
            Ok(_) => ToolResult::ok(format!("Stored memory: {}", string(&args, "key")?)),
            Err(e) => ToolResult {
                success: false,
                output: Default::default(),
                error: Some(if self.arm == "C1" {
                    match e.to_string().as_str() {
                        "same key" => "Correction rejected. Keep supersedes unchanged and choose a DIFFERENT destination key or reuse the correct record.".to_owned(),
                        "old body mismatch" => "Correction rejected. Copy the original text exactly without key, category or score.".to_owned(),
                        "target unavailable" => "Correction rejected. Use the old key of your own recalled record, not its category.".to_owned(),
                        _ => format!("No write committed: {e}"),
                    }
                } else {
                    e.to_string()
                }),
            },
        })
    }
}

#[cfg(test)]
#[tokio::test]
async fn c5_rejects_reference_bound_to_another_owner() -> Result<()> {
    // C5 never issues a foreign ref. Inject the bad binding behind the display
    // boundary to exercise the resolver even if issuance were to regress.
    let tmp = tempfile::tempdir()?;
    let job = json!({
        "agent":"ops","read_memory_from":["peer"],"config":{"search":"bm25"},
        "setup":{"memory":[{"id":"source","agent":"peer","key":"note","content":"old",
            "scope":"shared","category":"core","pinned":false}]}
    });
    let (config, memory, seed) = memory::setup(tmp.path(), &job, "", "").await?;
    let rows = job["setup"]["memory"]
        .as_array()
        .context("fixture")?
        .clone();
    let policy = Arc::new(SecurityPolicy::default());
    let tool = Simulated {
        original: MemoryStoreTool::new(memory, policy.clone()),
        policy,
        arm: "C5".into(),
        owner: "ops".into(),
        log: Arc::new(Mutex::new(vec![json!({"source":"explicit","hits":[{
            "row":seed[0]["id"], "ref":"r1","owner":"peer","eligible":true,
            "key":"note","text":"old"
        }]})])),
        seed: Arc::new(seed.clone()),
        rows: Arc::new(Mutex::new(rows.clone())),
    };
    let result = tool
        .execute(json!({"supersedes":"r1","content":"new"}))
        .await?;
    assert!(!result.success);
    assert_eq!(
        result.error.as_deref(),
        Some("Reference is not writable by this agent")
    );
    assert_eq!(*tool.rows.lock(), rows);
    assert_eq!(memory::snapshot(&config)?, seed);
    Ok(())
}
