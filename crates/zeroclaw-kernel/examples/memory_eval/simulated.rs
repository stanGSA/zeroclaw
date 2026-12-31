use super::*;
use zeroclaw_api::attribution::ToolKind;
use zeroclaw_api::tool::{Tool, ToolResult};
use zeroclaw_config::policy::ToolOperation;
use zeroclaw_tools::memory_store::MemoryStoreTool;

pub struct Simulated {
    pub original: MemoryStoreTool,
    pub policy: Arc<SecurityPolicy>,
    pub arm: char,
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
    fn simulate(&self, args: &Value) -> Result<Value> {
        self.policy
            .enforce_tool_operation(ToolOperation::Act, self.name())
            .map_err(anyhow::Error::msg)?;
        let key = string(args, "key")?;
        let content = string(args, "content")?;
        let correction = args.get("supersedes").is_some()
            || args.get("supersedes_content").is_some()
            || self.arm == 'D';
        ensure!(
            args.get("agent").is_none() && args.get("agent_id").is_none(),
            "cannot specify owner"
        );
        let mut rows = self.rows.lock();
        let owned = |r: &&Value| r["agent"] == self.owner && r["scope"] == "shared";
        let current = rows.iter().filter(owned).find(|r| r["key"] == key);
        let mut old_id = Value::Null;
        if correction {
            ensure!(matches!(self.arm, 'C' | 'D'), "unsupported correction");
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
        if self.arm == 'D' {
            "memory_correct"
        } else {
            "memory_store"
        }
    }
    fn description(&self) -> &str {
        match self.arm {
            'B' => {
                "Store long-term facts. Before updating a fact, recall the relevant memories and reuse the original key for that fact. Preserve other facts."
            }
            'C' => {
                "Store a long-term fact. For a correction, first recall the old memory. Provide its key and exact full content in supersedes and supersedes_content, plus a different key and the correct content. Reuse an existing correct record. Only replace your own shared unpinned core record. Clarify ambiguous targets."
            }
            'D' => {
                "Correct one of your own shared unpinned core memories. Recall it first. Provide the old key and exact full old content, a different destination key and the correct content. Reuse an existing correct record. Clarify ambiguous targets."
            }
            _ => self.original.description(),
        }
    }
    fn parameters_schema(&self) -> Value {
        let mut schema = self.original.parameters_schema();
        if matches!(self.arm, 'C' | 'D') {
            schema["properties"]["supersedes"] = json!({"type":"string","description":"Old key to replace. Pair with supersedes_content."});
            schema["properties"]["supersedes_content"] = json!({"type":"string","description":"Verbatim old body, without category, key or score."});
            if self.arm == 'D' {
                schema["required"] = json!(["key", "content", "supersedes", "supersedes_content"]);
            }
        }
        schema
    }
    async fn execute(&self, args: Value) -> Result<ToolResult> {
        Ok(match self.simulate(&args) {
            Ok(v) if v["action"] == "supersede" => ToolResult::ok(v.to_string()),
            Ok(_) => ToolResult::ok(format!("Stored memory: {}", string(&args, "key")?)),
            Err(e) => ToolResult {
                success: false,
                output: Default::default(),
                error: Some(e.to_string()),
            },
        })
    }
}
