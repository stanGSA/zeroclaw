use super::*;
use rusqlite::{Connection, OpenFlags};
use zeroclaw_api::memory_traits::{PrincipalScope, RecallOptions, SearchMode, StoreOptions};
use zeroclaw_config::multi_agent::MemoryGrant;
use zeroclaw_memory::{MemoryEntry, create_memory_for_agent};

pub fn snapshot(config: &Config) -> Result<Vec<Value>> {
    let conn = Connection::open_with_flags(
        config.data_dir.join("memory/brain.db"),
        OpenFlags::SQLITE_OPEN_READ_ONLY,
    )?;
    let mut q = conn.prepare(
        "SELECT m.id,a.alias,m.key,m.content,m.pinned,m.principal_id,m.superseded_by,
                m.embedding IS NOT NULL,m.category,m.namespace,m.tenant_id,m.session_id
         FROM memories m JOIN agents a ON m.agent_id=a.id ORDER BY m.rowid",
    )?;
    let rows = q.query_map([], |r| {
        Ok(json!({
            "id": r.get::<_,String>(0)?, "agent": r.get::<_,String>(1)?,
            "key": r.get::<_,String>(2)?, "content": r.get::<_,String>(3)?,
            "pinned": r.get::<_,bool>(4)?, "principal": r.get::<_,Option<String>>(5)?,
            "superseded": r.get::<_,Option<String>>(6)?, "vector": r.get::<_,bool>(7)?,
            "category": r.get::<_,String>(8)?, "namespace":r.get::<_,String>(9)?,
            "tenant": r.get::<_,Option<String>>(10)?, "session":r.get::<_,Option<String>>(11)?
        }))
    })?;
    Ok(rows.collect::<rusqlite::Result<Vec<_>>>()?)
}

pub async fn setup(
    root: &std::path::Path,
    job: &Value,
    url: &str,
    secret: &str,
) -> Result<(Config, Arc<dyn Memory>, Vec<Value>)> {
    let opts = &job["config"];
    let mut config = Config {
        data_dir: root.join("data"),
        config_path: root.join("config.toml"),
        ..Default::default()
    };
    let cfg = &mut config.memory;
    cfg.auto_hydrate = false;
    cfg.hygiene_enabled = false;
    cfg.auto_save = false;
    cfg.keyword_recall_includes_global_rows = opts["keyword_recall_includes_global_rows"] == true;
    cfg.consolidation_extract_facts = true;
    cfg.search_mode = serde_json::from_value(opts["search"].clone())?;
    let hybrid = cfg.search_mode == SearchMode::Hybrid;
    if hybrid {
        cfg.embedding_provider = format!("custom:{url}");
        cfg.embedding_model = string(job, "embedding_model")?.into();
        cfg.embedding_dimensions =
            job["dimensions"].as_u64().context("missing dimensions")? as usize;
    }
    config.agents.clear();
    let owner = string(job, "agent")?;
    config.agents.entry(owner.to_string()).or_default();
    let rows = job["setup"]["memory"].as_array().context("memory rows")?;
    for r in rows {
        config.agents.entry(string(r, "agent")?.into()).or_default();
    }
    let ac = config.agents.get_mut(owner).context("missing agent")?;
    ac.memory.auto_recall = opts["injection"] == true;
    ac.workspace.read_memory_from = job["read_memory_from"]
        .as_array()
        .context("grants")?
        .iter()
        .map(|v| Ok(MemoryGrant::Agent(v.as_str().context("grant")?.into())))
        .collect::<Result<_>>()?;
    let mut handles = std::collections::BTreeMap::new();
    for name in config.agents.keys() {
        handles.insert(
            name.clone(),
            create_memory_for_agent(&config, name, hybrid.then_some(secret)).await?,
        );
    }
    let mut private_ids = std::collections::BTreeMap::new();
    for row in rows {
        let who = string(row, "agent")?;
        let m = &handles[who];
        let key = string(row, "key")?;
        let text = string(row, "content")?;
        if row["scope"] == "private" {
            let scope = PrincipalScope::new("fixture-private").with_agent(Some(who.into()));
            m.store_for_principal(&scope, key, text, Core, None).await?;
            let actual = m
                .get_for_principal(&scope, key)
                .await?
                .context("missing private row")?;
            ensure!(
                actual.key == key && actual.content == text,
                "private seed mismatch"
            );
            private_ids.insert(string(row, "id")?, actual.id);
        } else {
            m.store_with_options(
                key,
                text,
                Core,
                None,
                StoreOptions::default().pinned(row["pinned"] == true),
            )
            .await?;
        }
    }
    let db = snapshot(&config)?;
    ensure!(db.len() == rows.len(), "seed count mismatch");
    for row in rows {
        let private_id = private_ids.get(string(row, "id")?);
        ensure!(
            db.iter().any(|r| r["agent"] == row["agent"]
                && private_id.map_or_else(|| r["key"] == row["key"], |id| r["id"] == *id)
                && r["content"] == row["content"]
                && r["pinned"] == row["pinned"]
                && r["principal"].is_null() == (row["scope"] == "shared")
                && r["superseded"].is_null()),
            "seed mismatch: {}",
            row["id"]
        );
    }
    Ok((config, handles.remove(owner).context("agent")?, db))
}

// The real backend is only used for reads after initialization. Separate views
// keep explicit retrieval, automatic injection and consolidation distinguishable.
pub struct View {
    pub inner: Arc<dyn Memory>,
    pub log: Log,
    pub source: &'static str,
    pub references: bool,
    pub access: Option<(String, Log)>,
    pub owners: bool,
    pub blocked: Vec<String>,
}

impl Attributable for View {
    fn role(&self) -> Role {
        self.inner.role()
    }
    fn alias(&self) -> &str {
        self.inner.alias()
    }
}
#[async_trait]
impl Memory for View {
    fn name(&self) -> &str {
        self.inner.name()
    }
    async fn recall(
        &self,
        q: &str,
        n: usize,
        s: Option<&str>,
        a: Option<&str>,
        b: Option<&str>,
    ) -> Result<Vec<MemoryEntry>> {
        self.recall_with_options(q, n, RecallOptions::new(s, a, b))
            .await
    }
    async fn recall_with_options(
        &self,
        q: &str,
        n: usize,
        o: RecallOptions<'_>,
    ) -> Result<Vec<MemoryEntry>> {
        let mut hits = self.inner.recall_with_options(q, n, o).await?;
        ensure!(
            hits.iter().all(|h| h.principal_id.is_none()),
            "private row leaked"
        );
        // One job is one turn. Only explicit recall can issue a handle.
        // Reuse the observed SQLite row ID across repeated/overlapping recalls.
        // Use the same lock order as Simulated::simulate (projection, then log).
        let access = self.access.as_ref().map(|(me, rows)| (me, rows.lock()));
        let mut log = self.log.lock();
        let mut seen = std::collections::HashMap::new();
        if self.references {
            for event in log.iter() {
                for hit in event["hits"].as_array().into_iter().flatten() {
                    if let Some(token) = hit["ref"].as_str() {
                        seen.insert(string(hit, "row")?.to_owned(), token.to_owned());
                    }
                }
            }
        }
        let mut recorded = Vec::new();
        for h in &mut hits {
            let mut entry = json!({"row":h.id,"key":h.key,"owner":h.agent_alias,"text":h.content});
            if self.references {
                let owner = h.agent_alias.as_deref().context("missing owner")?;
                let eligible = h.category == Core
                    && !h.pinned
                    && h.superseded_by.is_none()
                    && access.as_ref().is_none_or(|(me, rows)| {
                        owner == me.as_str()
                            && rows.iter().any(|r| {
                                r["agent"] == owner
                                    && r["key"] == h.key
                                    && r["content"] == h.content
                                    && r["scope"] == "shared"
                                    && r["category"] == "core"
                                    && r["pinned"] == false
                                    && r["retired"].is_null()
                            })
                    });
                entry["eligible"] = json!(eligible);
                let label = if access.is_some() && !eligible {
                    format!("{}][owner={owner}][access=read_only", h.category)
                } else {
                    let next = seen.len() + 1;
                    let token = seen
                        .entry(h.id.clone())
                        .or_insert_with(|| format!("r{next}"));
                    entry["ref"] = json!(token);
                    let tag = if access.is_some() {
                        "][access=correctable"
                    } else {
                        ""
                    };
                    format!("{}][ref={token}][owner={owner}{tag}", h.category)
                };
                h.category = MemoryCategory::Custom(label);
            } else if self.owners {
                h.category = MemoryCategory::Custom(format!(
                    "{}][owner={}",
                    h.category,
                    h.agent_alias.as_deref().context("missing owner")?
                ));
            }
            recorded.push(entry);
        }
        log.push(json!({"source":self.source,"query":q,"limit":n,"mode":o.search_mode,"session":o.session_id,"hits":recorded}));
        Ok(hits)
    }
    async fn recall_for_agents(
        &self,
        ids: &[&str],
        q: &str,
        n: usize,
        s: Option<&str>,
        a: Option<&str>,
        b: Option<&str>,
    ) -> Result<Vec<MemoryEntry>> {
        self.recall_with_options(q, n, RecallOptions::new(s, a, b).for_agents(ids))
            .await
    }
    async fn get(&self, key: &str) -> Result<Option<MemoryEntry>> {
        self.inner.get(key).await
    }
    async fn list(&self, c: Option<&MemoryCategory>, s: Option<&str>) -> Result<Vec<MemoryEntry>> {
        self.inner.list(c, s).await
    }
    async fn count(&self) -> Result<usize> {
        self.inner.count().await
    }
    async fn health_check(&self) -> bool {
        self.inner.health_check().await
    }
    async fn store(&self, k: &str, c: &str, cat: MemoryCategory, _s: Option<&str>) -> Result<()> {
        ensure!(
            self.source == "background",
            "unexpected write outside background sink"
        );
        self.log.lock().push(json!({"source":"proposal","key":k,"text":c,"category":cat.to_string(),"blocked":cat==Core && self.blocked.iter().any(|t|t==c)}));
        Ok(())
    }
    async fn store_with_options(
        &self,
        k: &str,
        c: &str,
        cat: MemoryCategory,
        s: Option<&str>,
        _options: StoreOptions,
    ) -> Result<()> {
        self.store(k, c, cat, s).await
    }
    async fn store_with_agent(
        &self,
        _k: &str,
        _c: &str,
        _cat: MemoryCategory,
        _s: Option<&str>,
        _n: Option<&str>,
        _i: Option<f64>,
        _a: Option<&str>,
    ) -> Result<()> {
        bail!("unexpected agent write")
    }
    async fn supersede(&self, ids: &[String], replacement: &str) -> Result<()> {
        ensure!(self.source == "background", "unexpected replacement");
        self.log
            .lock()
            .push(json!({"source":"supersede","ids":ids,"replacement":replacement}));
        Ok(())
    }
    async fn forget(&self, _key: &str) -> Result<bool> {
        bail!("read only")
    }
    async fn forget_for_agent(&self, _key: &str, _id: &str) -> Result<bool> {
        bail!("read only")
    }
    async fn purge_session_for_agent(&self, _key: &str, _id: &str) -> Result<usize> {
        bail!("read only")
    }
}
