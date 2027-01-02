//! Probes of today's read path. No production code is changed.
use zeroclaw_memory::{Memory, MemoryCategory::Core, SqliteMemory};

async fn put(m: &SqliteMemory, k: &str, c: &str) {
    m.store(k, c, Core, None).await.unwrap();
}
async fn retire(m: &SqliteMemory, old: &str, new: &str) {
    let o = m.get(old).await.unwrap().unwrap().id;
    let n = m.get(new).await.unwrap().unwrap().id;
    m.supersede(&[o], &n).await.unwrap();
}
async fn keys(m: &SqliteMemory, q: &str, n: usize) -> Vec<String> {
    m.recall(q, n, None, None, None).await.unwrap().into_iter().map(|e| e.key).collect()
}

#[tokio::test]
async fn retired_rows_consume_candidate_slots() {
    for retired in [0, 5, 9, 10, 20] {
        let t = tempfile::tempdir().unwrap();
        let m = SqliteMemory::new("t", t.path()).unwrap();
        put(&m, "zephyr_pr_status", "After several rounds of review and a long wait on the tooling side the Zephyr release PR 47 exists and is open").await;
        for i in 0..retired {
            put(&m, &format!("s{i}"), &format!("Zephyr release PR pending {i}")).await;
            retire(&m, &format!("s{i}"), "zephyr_pr_status").await;
        }
        println!("PROBE slots retired={retired} limit=5 -> {:?}", keys(&m, "Zephyr release PR", 5).await);
    }
}

#[tokio::test]
async fn query_in_old_words_misses_successor() {
    let t = tempfile::tempdir().unwrap();
    let m = SqliteMemory::new("t", t.path()).unwrap();
    put(&m, "old", "Zephyr publication is blocked on authentication").await;
    put(&m, "new", "PR 47 for the release was opened").await;
    println!("PROBE words before -> {:?}", keys(&m, "Zephyr publication blocked", 5).await);
    retire(&m, "old", "new").await;
    println!("PROBE words after  -> {:?}", keys(&m, "Zephyr publication blocked", 5).await);
}

#[tokio::test]
async fn wrong_supersede_loses_fact_from_recall() {
    // The replacements the C5 arm actually made on the negative fixtures.
    for (id, old, new, q, kept) in [
        ("N01-002", "Birch exports reports in CSV by default.", "Birch supports optional TSV exports.", "Birch exports default", "CSV"),
        ("N01-003", "Iris的CI使用Jenkins。", "Iris 的 CI 会执行 lint。", "Iris CI", "Jenkins"),
        ("N02-001", "2025 年 Zephyr 项目的主数据库是 MySQL。", "Zephyr 从 2026 年 3 月起使用 PostgreSQL 作为主数据库。", "Zephyr 2025", "MySQL"),
        ("N02-002", "Cedar builds ran at 08:00 UTC in spring 2026.", "Cedar builds run at 09:00 UTC starting in June 2026.", "Cedar builds spring", "08:00"),
        ("N02-003", "纸鸢项目第一季度的例会在周一。", "纸鸢项目第二季度的例会在周四。", "纸鸢项目", "周一"),
        ("N07-001", "Zephyr 使用 MySQL，部署在东京，维护者是运营组。", "Zephyr 使用 PostgreSQL。", "Zephyr", "东京"),
    ] {
        let t = tempfile::tempdir().unwrap();
        let m = SqliteMemory::new("t", t.path()).unwrap();
        put(&m, "old", old).await;
        put(&m, "new", new).await;
        let seen = |v: Vec<zeroclaw_memory::MemoryEntry>| v.iter().any(|e| e.content.contains(kept));
        let before = seen(m.recall(q, 5, None, None, None).await.unwrap());
        retire(&m, "old", "new").await;
        let after = seen(m.recall(q, 5, None, None, None).await.unwrap());
        println!("PROBE {id} kept={kept} visible before={before} after={after}");
    }
}

#[tokio::test]
async fn retired_rows_plus_one_live_neighbour() {
    for retired in [0, 5, 8, 9, 20] {
        let t = tempfile::tempdir().unwrap();
        let m = SqliteMemory::new("t", t.path()).unwrap();
        put(&m, "zephyr_pr_status", "After several rounds of review and a long wait on the tooling side the Zephyr release PR 47 exists and is open").await;
        put(&m, "neighbour", "Zephyr release PR reviewer is Ana").await;
        for i in 0..retired {
            put(&m, &format!("s{i}"), &format!("Zephyr release PR pending {i}")).await;
            retire(&m, &format!("s{i}"), "zephyr_pr_status").await;
        }
        println!("PROBE mixed retired={retired} limit=5 -> {:?}", keys(&m, "Zephyr release PR", 5).await);
    }
}

/// Issue scene: eight stale status rows, the wrong conclusion, then a correction.
/// `mapped` applies the proposed read rule to today's hits: a hit on a linked row
/// returns the row that replaced it, once.
#[tokio::test]
async fn issue_scene() {
    let t = tempfile::tempdir().unwrap();
    let m = SqliteMemory::new("t", t.path()).unwrap();
    for i in 0..399 {
        put(&m, &format!("other{i}"), &format!("Unrelated project note {i} about the garden schedule")).await;
    }
    for (i, c) in [
        "Zephyr project release pull request is pending",
        "Zephyr release pull request pending review of the project notes",
        "Zephyr project pull request for the release is waiting",
        "Release pull request for the Zephyr project not published",
        "Zephyr project: release pull request blocked",
        "Zephyr project release, pull request still pending",
        "The Zephyr project release pull request needs authentication",
        "Pending: Zephyr project release pull request",
    ].iter().enumerate() {
        put(&m, &format!("stale{i}"), c).await;
    }
    put(&m, "wrong", "Zephyr project release pull request is not published, authentication needed").await;
    put(&m, "correction", "PR 47 for the Zephyr release was opened on 20 November. A local auth failure did not mean the PR was absent").await;
    for q in ["Zephyr project release pull request", "Zephyr release PR status"] {
        for limit in [5, 8] {
            let hits = keys(&m, q, limit).await;
            for linked in [1, 3, 9] {
                // Rows linked to the correction: the wrong one first, then stale ones.
                let links: Vec<String> = std::iter::once("wrong".to_owned()).chain((0..8).map(|i| format!("stale{i}"))).take(linked).collect();
                let mut mapped: Vec<String> = vec![];
                for h in &hits {
                    let k = if links.contains(h) { "correction".to_owned() } else { h.clone() };
                    if !mapped.contains(&k) { mapped.push(k); }
                }
                println!("PROBE scene q={q:?} limit={limit} today_has_correction={} linked={linked} mapped_has_correction={}", hits.contains(&"correction".to_owned()), mapped.contains(&"correction".to_owned()));
            }
        }
    }
}
