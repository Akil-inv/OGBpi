//! The setup file `ogbpi.toml`: users and settings. Read-only to the core.
//!
//! Only known keys and allowed values are accepted. An invalid file keeps the
//! last good one (the caller decides) and raises a health alert.

use std::path::Path;

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields, default)]
pub struct Config {
    pub users: Vec<String>,
    pub settings: Settings,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields, default)]
pub struct Settings {
    /// Disks above this size are suggested as a vault (a suggestion only).
    pub vault_min_size_gb: u64,
    /// Space on the vault that is never written into.
    pub vault_reserve_gb: u64,
    pub idle_shutdown_min: u32,
    /// Overnight vault check window, local time "HH:MM-HH:MM".
    pub vault_check_window: String,
    /// "field" (default) or "testbed". See docs/DECISIONS.md, Power profiles.
    pub profile: String,
    /// Last day of the test-bed profile, local "YYYY-MM-DD" (required for testbed).
    pub testbed_until: String,
}

impl Default for Config {
    fn default() -> Self {
        Config {
            users: vec!["Owner".into()],
            settings: Settings::default(),
        }
    }
}

impl Default for Settings {
    fn default() -> Self {
        Settings {
            vault_min_size_gb: 512,
            vault_reserve_gb: 10,
            idle_shutdown_min: 15,
            vault_check_window: "02:00-04:00".into(),
            profile: "field".into(),
            testbed_until: String::new(),
        }
    }
}

pub const GB: u64 = 1_000_000_000;

impl Config {
    pub fn parse(text: &str) -> Result<Config, String> {
        let c: Config = toml::from_str(text).map_err(|e| e.to_string())?;
        c.validate()?;
        Ok(c)
    }

    pub fn load(path: &Path) -> Result<Config, String> {
        match std::fs::read_to_string(path) {
            Ok(t) => Config::parse(&t),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Config::default()),
            Err(e) => Err(e.to_string()),
        }
    }

    pub fn validate(&self) -> Result<(), String> {
        if self.users.is_empty() {
            return Err("at least one user is needed".into());
        }
        for u in &self.users {
            if u.trim().is_empty() || u.len() > 32 || u.chars().any(|c| c.is_control() || c == '/' || c == '\\') {
                return Err(format!("user name not allowed: {u:?}"));
            }
        }
        let mut seen = std::collections::BTreeSet::new();
        for u in &self.users {
            if !seen.insert(u.to_lowercase()) {
                return Err(format!("user listed twice: {u}"));
            }
        }
        let s = &self.settings;
        if !(1..=100_000).contains(&s.vault_min_size_gb) {
            return Err("vault_min_size_gb must be 1–100000".into());
        }
        if !(1..=500).contains(&s.vault_reserve_gb) {
            return Err("vault_reserve_gb must be 1–500".into());
        }
        // 0 is still read (older files) but means the default 15: "never" is the test-bed profile.
        if s.idle_shutdown_min != 0 && !(5..=240).contains(&s.idle_shutdown_min) {
            return Err("idle_shutdown_min must be 5–240".into());
        }
        match s.profile.as_str() {
            "field" => {}
            "testbed" => {
                if !is_date(&s.testbed_until) {
                    return Err("testbed needs testbed_until, the last day, like 2026-12-17".into());
                }
            }
            _ => return Err("profile must be field or testbed".into()),
        }
        if !s.testbed_until.is_empty() && !is_date(&s.testbed_until) {
            return Err("testbed_until must look like 2026-12-17".into());
        }
        parse_window(&s.vault_check_window).ok_or("vault_check_window must look like 02:00-04:00")?;
        Ok(())
    }

    pub fn vault_min_size(&self) -> u64 {
        self.settings.vault_min_size_gb * GB
    }

    pub fn reserve_bytes(&self) -> u64 {
        self.settings.vault_reserve_gb * GB
    }
}

/// "YYYY-MM-DD" with a plausible month and day.
pub fn is_date(s: &str) -> bool {
    let p: Vec<&str> = s.split('-').collect();
    p.len() == 3
        && p[0].len() == 4
        && p[1].len() == 2
        && p[2].len() == 2
        && p.iter().all(|x| x.bytes().all(|b| b.is_ascii_digit()))
        && (1..=12).contains(&p[1].parse::<u32>().unwrap_or(0))
        && (1..=31).contains(&p[2].parse::<u32>().unwrap_or(0))
}

/// "HH:MM-HH:MM" → minutes after midnight (start, end).
pub fn parse_window(s: &str) -> Option<(u32, u32)> {
    let (a, b) = s.split_once('-')?;
    let m = |t: &str| -> Option<u32> {
        let (h, mi) = t.trim().split_once(':')?;
        let (h, mi): (u32, u32) = (h.parse().ok()?, mi.parse().ok()?);
        (h < 24 && mi < 60).then_some(h * 60 + mi)
    };
    Some((m(a)?, m(b)?))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn defaults_and_example() {
        assert_eq!(Config::parse("").unwrap(), Config::default());
        let c = Config::parse("users = [\"Akilan\", \"Son\"]\n[settings]\nvault_reserve_gb = 20\n").unwrap();
        assert_eq!(c.users, vec!["Akilan", "Son"]);
        assert_eq!(c.reserve_bytes(), 20 * GB);
        assert_eq!(c.settings.vault_min_size_gb, 512);
    }

    #[test]
    fn rejects_unknown_and_bad_values() {
        assert!(Config::parse("colour = 1").is_err());
        assert!(Config::parse("[settings]\nvault_reserve_gb = 0").is_err());
        assert!(Config::parse("users = [\"../x\"]").is_err());
        assert!(Config::parse("users = [\"A\", \"a\"]").is_err());
        assert!(Config::parse("[settings]\nvault_check_window = \"25:00-04:00\"").is_err());
    }
}
