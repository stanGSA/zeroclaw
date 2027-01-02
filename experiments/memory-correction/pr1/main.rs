//! Experimental isolated worker. One JSON job on stdin, one observation on stdout.
use anyhow::{Context, Result, bail, ensure};
use async_trait::async_trait;
use memory::View;
use parking_lot::Mutex;
use serde_json::{Value, json};
use std::sync::Arc;
use zeroclaw_api::attribution::{Attributable, Role};
use zeroclaw_config::schema::Config;
use zeroclaw_memory::{Memory, MemoryCategory, MemoryCategory::Core};
use zeroclaw_providers::openai::OpenAiModelProvider;

// Same read-only recorder and snapshot checks as the original E/F worker.
#[path = "../../../crates/zeroclaw-kernel/examples/memory_eval/memory.rs"]
mod memory;

type Log = Arc<Mutex<Vec<Value>>>;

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
        "http://{}:{}/v1",
        std::net::Ipv4Addr::LOCALHOST,
        job["port"].as_u64().context("port")?
    );
    let secret = string(&job, "nonce")?;
    let (config, inner, before) = memory::setup(tmp.path(), &job, &url, secret).await?;
    let log: Log = Default::default();
    ensure!(
        job["arm"] == "E" && job["local_filter"] == json!([]),
        "the gateway and proposal sink must not filter writes"
    );
    let mem = View {
        inner,
        log: log.clone(),
        source: "background",
        references: false,
        access: None,
        owners: false,
        blocked: vec![],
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
    let trigger =
        job["background"]["auto_save"] == true && zeroclaw_memory::meets_autosave_min_length(user);
    result["trigger"] = json!(trigger);
    if trigger {
        let mut writes = zeroclaw_api::memory_traits::TurnMemoryWrites::default();
        // This replay has final bodies only, with one synthetic key per write.
        let saved = job["background"]["simulated_commits"]
            .as_array()
            .context("missing simulated commits")?;
        for (i, c) in saved.iter().enumerate() {
            let key = format!("write{i}");
            let body = c.as_str().context("invalid saved fact")?;
            writes.record_batch([(key.as_str(), Some(body))], false);
        }
        let mut report = Default::default();
        zeroclaw_memory::consolidation::consolidate_turn_with_writes(
            &provider,
            model,
            temperature,
            &mem,
            &config.memory,
            user,
            string(&job["background"], "assistant_reply")?,
            &writes,
            &mut report,
        )
        .await?;
        result["dedup_skips"] = json!(report.duplicates_skipped);
    }
    result["duration_ms"] = json!(start.elapsed().as_millis());
    ensure!(memory::snapshot(&config)? == before, "database changed");
    result["unchanged"] = json!(true);
    result["events"] = json!(&*log.lock());
    result["seed"] = json!(before);
    println!("{result}");
    Ok(())
}
