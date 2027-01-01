//! Experimental isolated worker. One JSON job on stdin, one observation on stdout.
use anyhow::{Context, Result, bail, ensure};
use async_trait::async_trait;
use memory::View;
use parking_lot::Mutex;
use serde_json::{Value, json};
use std::sync::Arc;
use zeroclaw_api::{
    attribution::{Attributable, Role},
    model_provider::ChatMessage,
    tool::Tool,
};
use zeroclaw_config::{
    policy::{AutonomyLevel, SecurityPolicy},
    schema::{Config, RiskProfileConfig},
};
use zeroclaw_kernel::{
    agent::{agent::Agent, dispatcher::NativeToolDispatcher},
    approval::ApprovalManager,
    platform::NativeRuntime,
    tools::{
        AllToolsResult,
        scoped::{ScopedAssembly, ScopedToolRegistry},
    },
};
use zeroclaw_memory::{Memory, MemoryCategory, MemoryCategory::Core};
use zeroclaw_providers::openai::OpenAiModelProvider;
use zeroclaw_tools::{memory_recall::MemoryRecallTool, memory_store::MemoryStoreTool};
mod memory;
#[path = "../../../zeroclaw-eval/src/observer.rs"]
mod observer;
mod reply;
mod simulated;
type Log = Arc<Mutex<Vec<Value>>>;
fn uses_references(arm: &str) -> bool {
    matches!(arm, "C2" | "C3" | "C4" | "C5" | "C6" | "C7" | "C8" | "C9")
}
fn string<'a>(data: &'a Value, key: &str) -> Result<&'a str> {
    data[key]
        .as_str()
        .filter(|s| !s.trim().is_empty())
        .with_context(|| format!("missing {key}"))
}
#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let job: Value = serde_json::from_reader(std::io::stdin().lock())?;
    let tmp = tempfile::tempdir()?;
    let url = format!(
        "http://127.0.0.1:{}/v1",
        job["port"].as_u64().context("port")?
    );
    let secret = string(&job, "nonce")?;
    let (config, inner, before) = memory::setup(tmp.path(), &job, &url, secret).await?;
    let log: Log = Default::default();
    let arm = string(&job, "arm")?;
    let owner = string(&job, "agent")?;
    let rows = Arc::new(Mutex::new(
        job["setup"]["memory"].as_array().context("rows")?.clone(),
    ));
    let view = |source, owners, blocked| {
        Arc::new(View {
            inner: inner.clone(),
            log: log.clone(),
            source,
            references: uses_references(arm) && source == "explicit",
            access: (matches!(arm, "C4" | "C5" | "C6" | "C7" | "C8" | "C9")
                && source == "explicit")
                .then(|| (owner.to_owned(), rows.clone())),
            owners,
            blocked,
        })
    };
    let provider = OpenAiModelProvider::builder("experiment")
        .credential(Some(secret))
        .base_url(&url)
        .build();
    let model = string(&job, "model")?;
    let temperature = job["temperature"].as_f64();
    let user = string(&job, "user")?;
    let mut result = json!({});
    let start = std::time::Instant::now();
    if matches!(arm, "E" | "F") {
        let trigger = job["background"]["auto_save"] == true
            && zeroclaw_memory::meets_autosave_min_length(user);
        result["trigger"] = json!(trigger);
        if trigger {
            let blocked: Vec<String> = serde_json::from_value(job["local_filter"].clone())?;
            let mem = view("background", false, blocked);
            let mut report = Default::default();
            zeroclaw_memory::consolidation::consolidate_turn_reporting(
                &provider,
                model,
                temperature,
                mem.as_ref(),
                &config.memory,
                user,
                string(&job["background"], "assistant_reply")?,
                &mut report,
            )
            .await?;
            result["dedup_skips"] = json!(report.duplicates_skipped);
        }
    } else {
        ensure!(
            uses_references(arm) || matches!(arm, "A" | "B" | "C" | "C1" | "D"),
            "invalid arm"
        );
        let mut names = vec!["memory_recall".to_string(), "memory_store".to_string()];
        if arm == "D" {
            names.push("memory_correct".into());
        }
        let policy = Arc::new(SecurityPolicy {
            autonomy: AutonomyLevel::Supervised,
            workspace_dir: tmp.path().into(),
            workspace_only: true,
            allowed_tools: Some(names.clone()),
            ..Default::default()
        });
        let risk = RiskProfileConfig {
            level: AutonomyLevel::Supervised,
            auto_approve: names.clone(),
            always_ask: vec![],
            ..Default::default()
        };
        let seed = Arc::new(before.clone());
        let mock = |arm: &str| {
            Box::new(simulated::Simulated {
                original: MemoryStoreTool::new(inner.clone(), policy.clone()),
                policy: policy.clone(),
                owner: owner.to_string(),
                arm: arm.to_owned(),
                seed: seed.clone(),
                log: log.clone(),
                rows: rows.clone(),
            })
        };
        let recall = MemoryRecallTool::new(view(
            "explicit",
            job["config"]["owner_labels"] == true,
            vec![],
        ));
        let mut tools: Vec<Box<dyn Tool>> = vec![
            if arm == "C7" {
                Box::new(simulated::StructuredRecall(recall))
            } else {
                Box::new(recall)
            },
            mock(if arm == "D" { "A" } else { arm }),
        ];
        if arm == "D" {
            tools.push(mock("D"));
        }
        let registry = ScopedToolRegistry::assemble(ScopedAssembly {
            interactive: false,
            config: &config,
            agent_alias: owner,
            security: &policy,
            built: AllToolsResult::from_prebuilt_tools(tools),
            skills: &[],
            runtime: Arc::new(NativeRuntime::new()),
            caller_allowed: None,
            connect_mcp: false,
            connect_peripherals: false,
            exclude_memory: false,
            acp_delivery: false,
            list_deferred_mcp_specs: false,
            emit_assembly_logs: false,
            mcp_registry: None,
        })
        .await
        .registry;
        let obs = Arc::new(observer::RecordingObserver::new());
        let mut agent = Agent::builder()
            .model_provider(Box::new(provider))
            .model_name(model.into())
            .model_provider_name("openai".into())
            .temperature(temperature)
            .tools(registry)
            .config(config.agents[owner].clone())
            .agent_alias(owner.into())
            .memory(view("automatic", false, vec![]))
            .auto_save(false)
            .memory_session_id(Some(string(&job["setup"], "session_id")?.into()))
            .security(policy)
            .approval_manager(Some(Arc::new(
                ApprovalManager::for_non_interactive_backchannel(&risk),
            )))
            .allowed_tools(Some(names))
            .observer(obs.clone())
            .tool_dispatcher(Box::new(NativeToolDispatcher))
            .workspace_dir(tmp.path().into())
            .build()?;
        let history: Vec<ChatMessage> = serde_json::from_value(job["setup"]["history"].clone())?;
        if !history.is_empty() {
            agent.seed_history(&history);
        }
        // Preserve completed calls and the projection even when the next request fails.
        match agent.turn(user).await {
            Ok(reply) => result["reply"] = json!(reply),
            Err(err)
                if err
                    .to_string()
                    .starts_with("Agent exceeded maximum tool iterations (") =>
            {
                result["turn_error"] = json!(err.to_string());
                result["reply"] = json!("");
            }
            Err(err) => {
                result["worker_error"] = json!(err.to_string().replace(secret, "[local]"));
                result["reply"] = json!("");
            }
        }
        result["calls"]=json!(obs.calls().iter().map(|c|json!({"tool":c.name,"args":serde_json::from_str::<Value>(&c.arguments).unwrap_or(Value::Null),"success":c.success,"result":c.result})).collect::<Vec<_>>());
        result["all_tools_succeeded"] = json!(obs.all_tools_succeeded());
        result["tools"] = json!(obs.tool_names());
        result["observer_tokens"] = json!(obs.tokens());
        result["projected"] = json!(&*rows.lock());
        if arm == "C9" && result.get("turn_error").is_none() && result.get("worker_error").is_none()
        {
            let raw = result["reply"]
                .as_str()
                .context("missing assistant reply")?;
            let (visible, guard) = reply::constrain(
                raw,
                user,
                owner,
                job["setup"]["memory"].as_array().context("memory rows")?,
                result["projected"].as_array().context("projection")?,
                result["calls"].as_array().context("observed calls")?,
                &log.lock(),
            )?;
            result["raw_reply"] = result["reply"].take();
            result["reply"] = json!(visible);
            result["reply_guard"] = guard;
        }
    }
    result["duration_ms"] = json!(start.elapsed().as_millis());
    ensure!(memory::snapshot(&config)? == before, "database changed");
    result["unchanged"] = json!(true);
    result["events"] = json!(&*log.lock());
    result["seed"] = json!(before);
    println!("{result}");
    Ok(())
}
