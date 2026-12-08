//! fo-health's checks with a fake systemd.

use std::cell::RefCell;
use std::fs;
use std::path::Path;

use fo_core::health::{default_watched, Health, System};
use serde_json::json;

#[derive(Default)]
struct FakeSys {
    disabled: Vec<&'static str>,
    restarts: RefCell<Vec<String>>,
}
impl System for FakeSys {
    fn enabled(&self, unit: &str) -> bool {
        !self.disabled.contains(&unit)
    }
    fn restart(&self, unit: &str) -> Result<(), String> {
        self.restarts.borrow_mut().push(unit.into());
        Ok(())
    }
    fn exit_info(&self, _: &str) -> String {
        "ActiveState=failed ExecMainStatus=1".into()
    }
    fn journal_tail(&self, _: &str, _: usize) -> Vec<String> {
        vec!["Traceback: boom".into()]
    }
}

fn hb(dir: &Path, name: &str, v: serde_json::Value) {
    fs::create_dir_all(dir).unwrap();
    fs::write(dir.join(format!("{name}.json")), v.to_string()).unwrap();
}

#[test]
fn healthy_parts_are_ok_and_missing_units_absent() {
    let t = tempfile::tempdir().unwrap();
    let sys = FakeSys {
        disabled: vec!["fo-checks.service"],
        ..Default::default()
    };
    let mut h = Health::new(t.path(), default_watched());
    hb(t.path(), "screen", json!({"at": 1000, "drew": 999}));
    h.check(&sys, Some(&json!({"updated": 999})), 1000);
    assert_eq!(h.components["core"].state, "OK");
    assert_eq!(h.components["screen"].state, "OK");
    assert_eq!(h.components["checks"].state, "ABSENT");
    assert!(sys.restarts.borrow().is_empty());
}

#[test]
fn dead_screen_is_restarted_three_times_then_failed() {
    let t = tempfile::tempdir().unwrap();
    let sys = FakeSys {
        disabled: vec!["fo-checks.service"],
        ..Default::default()
    };
    let mut h = Health::new(t.path(), default_watched());
    let status = json!({"updated": 100});
    let mut now = 1000;
    for _ in 0..10 {
        h.check(&sys, Some(&status), now);
        now += 15;
    }
    assert_eq!(sys.restarts.borrow().len(), 3, "at most 3 restarts in 10 minutes");
    assert_eq!(h.components["screen"].state, "FAILED");
    assert!(h.components["screen"].reason.contains("no heartbeat"));
    // What happened was recorded: exit status and the log tail.
    assert!(h.pending.iter().any(|e| e.contains("ExecMainStatus=1")));
    assert!(h.pending.iter().any(|e| e.contains("Traceback: boom")));

    // It comes back (restarted by hand): OK again.
    hb(t.path(), "screen", json!({"at": now, "drew": 100}));
    h.check(&sys, Some(&status), now);
    assert_eq!(h.components["screen"].state, "OK");
}

#[test]
fn screen_drawing_an_old_status_counts_as_stuck() {
    let t = tempfile::tempdir().unwrap();
    let sys = FakeSys {
        disabled: vec!["fo-checks.service"],
        ..Default::default()
    };
    let mut h = Health::new(t.path(), default_watched());
    // Alive (fresh heartbeat), but the status changed 5 s ago and it still shows the old one.
    hb(t.path(), "screen", json!({"at": 1000, "drew": 990}));
    h.check(&sys, Some(&json!({"updated": 995})), 1000);
    assert_eq!(h.components["screen"].state, "DEGRADED");
    assert!(h.components["screen"].reason.starts_with("stuck"));
    // Within 3 s is fine.
    let mut h = Health::new(t.path(), default_watched());
    h.check(&sys, Some(&json!({"updated": 998})), 1000);
    assert_eq!(h.components["screen"].state, "OK");
}

#[test]
fn core_not_answering_is_failed() {
    let t = tempfile::tempdir().unwrap();
    let sys = FakeSys::default();
    let mut h = Health::new(t.path(), default_watched());
    h.check(&sys, None, 1000);
    assert_eq!(h.components["core"].state, "FAILED");
}
