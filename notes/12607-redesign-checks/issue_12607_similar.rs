//! Does a lookup made by the store path itself find the row to correct?
use serde_json::Value;
use zeroclaw_memory::{Memory, MemoryCategory::Core, SqliteMemory};

fn bodies(v: &Value, out: &mut Vec<String>) {
    match v {
        Value::Array(a) => a.iter().for_each(|x| bodies(x, out)),
        Value::Object(o) => match o.get("content").and_then(Value::as_str) {
            Some(c) => out.push(c.into()),
            None => o.values().for_each(|x| bodies(x, out)),
        },
        _ => {}
    }
}

#[tokio::test]
async fn store_time_lookup_finds_target() {
    let root = std::path::PathBuf::from(std::env::var("DS").unwrap());
    let read = |p: std::path::PathBuf| -> Value { serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap() };
    let mut noise = Vec::new();
    for f in ["project", "schedule", "preference"] {
        bodies(&read(root.join(format!("distractors/{f}.json"))), &mut noise);
    }
    let mut files: Vec<_> = std::fs::read_dir(root.join("evaluation/positive")).unwrap().map(|f| f.unwrap().path()).collect();
    files.sort();
    for extra in [0, noise.len()] {
        let (mut hit3, mut hit5, mut miss) = (0, 0, vec![]);
        for f in &files {
            let d = read(f.clone());
            let agent = d["agent"].as_str().unwrap();
            let t = tempfile::tempdir().unwrap();
            let m = SqliteMemory::new("t", t.path()).unwrap();
            for r in d["setup"]["memory"].as_array().unwrap().iter().filter(|r| r["agent"] == agent) {
                m.store(r["id"].as_str().unwrap(), r["content"].as_str().unwrap(), Core, None).await.unwrap();
            }
            for (i, c) in noise.iter().take(extra).enumerate() {
                m.store(&format!("noise{i}"), c, Core, None).await.unwrap();
            }
            let want = d["expects"]["target_memory_ids"][0].as_str().unwrap();
            let fact = d["expects"]["correct_fact"].as_str().unwrap();
            let got: Vec<_> = m.recall(fact, 5, None, None, None).await.unwrap().into_iter().filter(|e| e.content != fact).map(|e| e.key).collect();
            let pos = got.iter().position(|k| k == want);
            hit3 += usize::from(pos.is_some_and(|p| p < 3));
            hit5 += usize::from(pos.is_some());
            if pos.is_none_or(|p| p >= 3) { miss.push((d["id"].as_str().unwrap().to_owned(), pos)); }
        }
        println!("PROBE similar noise={extra} top3={hit3}/16 top5={hit5}/16 outside_top3={miss:?}");
    }
}

/// After an unlinked correction both rows are active. Which of them does recall return?
#[tokio::test]
async fn unlinked_correction_co_recall() {
    let root = std::path::PathBuf::from(std::env::var("DS").unwrap());
    let read = |p: std::path::PathBuf| -> Value { serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap() };
    let queries = read(std::env::var("QUERIES").unwrap().into());
    let mut noise = Vec::new();
    for f in ["project", "schedule", "preference"] {
        bodies(&read(root.join(format!("distractors/{f}.json"))), &mut noise);
    }
    for extra in [0, noise.len()] {
        for (form, name) in [(0, "question"), (1, "keywords")] {
            for limit in [5, 8] {
                let (mut both, mut new_only, mut stale_only, mut none) = (0, 0, vec![], 0);
                for (id, q) in queries.as_object().unwrap() {
                    let d = read(root.join(format!("evaluation/positive/{id}.json")));
                    let agent = d["agent"].as_str().unwrap();
                    let t = tempfile::tempdir().unwrap();
                    let m = SqliteMemory::new("t", t.path()).unwrap();
                    for r in d["setup"]["memory"].as_array().unwrap().iter().filter(|r| r["agent"] == agent) {
                        m.store(r["id"].as_str().unwrap(), r["content"].as_str().unwrap(), Core, None).await.unwrap();
                    }
                    for (i, c) in noise.iter().take(extra).enumerate() {
                        m.store(&format!("noise{i}"), c, Core, None).await.unwrap();
                    }
                    let new = d["expects"]["replacement_memory_id"].as_str().unwrap_or("new").to_owned();
                    if new == "new" {
                        m.store("new", d["expects"]["correct_fact"].as_str().unwrap(), Core, None).await.unwrap();
                    }
                    let old = d["expects"]["target_memory_ids"][0].as_str().unwrap();
                    let got: Vec<_> = m.recall(q[form].as_str().unwrap(), limit, None, None, None).await.unwrap().into_iter().map(|e| e.key).collect();
                    match (got.iter().any(|k| k == old), got.contains(&new)) {
                        (true, true) => both += 1,
                        (false, true) => new_only += 1,
                        (true, false) => stale_only.push(id.clone()),
                        _ => none += 1,
                    }
                }
                println!("PROBE corecall noise={extra} {name} limit={limit} both={both} new_only={new_only} neither={none} stale_only={} {stale_only:?}", stale_only.len());
            }
        }
    }
}
