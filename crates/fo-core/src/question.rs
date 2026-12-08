//! Questions to the user (core ↔ screen). The core asks; the user decides.
//!
//! An answer is accepted only if the question is still open, the disk is still
//! present, the option was offered, and (for Vault, which writes) it carries
//! the double-tap confirmation.

use serde::Serialize;

use crate::classify::{Indicator, Kind};

#[derive(Debug, Clone, Serialize)]
pub struct Question {
    pub id: u64,
    /// Device path of the disk the question is about.
    pub dev: String,
    pub label: String,
    pub size: u64,
    pub camera_bytes: u64,
    pub suggest: Kind,
    pub indicator: Indicator,
    pub options: Vec<Kind>,
}

#[derive(Debug, PartialEq, Eq)]
pub enum AnswerError {
    NotOpen,
    DiskGone,
    NotOffered,
    NeedsConfirm,
}

impl std::fmt::Display for AnswerError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            AnswerError::NotOpen => "question is no longer open",
            AnswerError::DiskGone => "the disk was removed",
            AnswerError::NotOffered => "that option was not offered",
            AnswerError::NeedsConfirm => "Vault writes to the disk: confirm with a double-tap",
        })
    }
}

/// Open questions, shown one after another in the order asked.
#[derive(Debug, Default)]
pub struct Questions {
    next_id: u64,
    open: Vec<Question>,
}

impl Questions {
    pub fn ask(
        &mut self,
        dev: &str,
        label: &str,
        size: u64,
        camera_bytes: u64,
        suggest: Kind,
        indicator: Indicator,
    ) -> u64 {
        // One question per disk.
        if let Some(q) = self.open.iter().find(|q| q.dev == dev) {
            return q.id;
        }
        self.next_id += 1;
        self.open.push(Question {
            id: self.next_id,
            dev: dev.into(),
            label: label.into(),
            size,
            camera_bytes,
            suggest,
            indicator,
            options: vec![Kind::CameraCard, Kind::Vault],
        });
        self.next_id
    }

    pub fn open(&self) -> &[Question] {
        &self.open
    }

    /// Disk pulled before an answer: its question is cancelled.
    pub fn cancel_for(&mut self, dev: &str) {
        self.open.retain(|q| q.dev != dev);
    }

    /// Check and take an answer. `disk_present` is checked by the caller at the moment of answering.
    pub fn answer(
        &mut self,
        id: u64,
        choice: Kind,
        confirm: bool,
        disk_present: bool,
    ) -> Result<Question, AnswerError> {
        let pos = self.open.iter().position(|q| q.id == id).ok_or(AnswerError::NotOpen)?;
        if !disk_present {
            self.open.remove(pos);
            return Err(AnswerError::DiskGone);
        }
        if !self.open[pos].options.contains(&choice) {
            return Err(AnswerError::NotOffered);
        }
        if choice == Kind::Vault && !confirm {
            return Err(AnswerError::NeedsConfirm);
        }
        Ok(self.open.remove(pos))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn qs() -> (Questions, u64) {
        let mut q = Questions::default();
        let id = q.ask("/dev/sda1", "Untitled", 1, 0, Kind::Vault, Indicator::Empty);
        (q, id)
    }

    #[test]
    fn vault_needs_confirmation() {
        let (mut q, id) = qs();
        assert_eq!(
            q.answer(id, Kind::Vault, false, true).unwrap_err(),
            AnswerError::NeedsConfirm
        );
        assert!(q.answer(id, Kind::Vault, true, true).is_ok());
        assert_eq!(
            q.answer(id, Kind::Vault, true, true).unwrap_err(),
            AnswerError::NotOpen,
            "answered once"
        );
    }

    #[test]
    fn camera_card_is_one_tap() {
        let (mut q, id) = qs();
        assert!(q.answer(id, Kind::CameraCard, false, true).is_ok());
    }

    #[test]
    fn pulled_disk_cancels_and_late_tap_rejected() {
        let (mut q, id) = qs();
        q.cancel_for("/dev/sda1");
        assert_eq!(
            q.answer(id, Kind::CameraCard, false, true).unwrap_err(),
            AnswerError::NotOpen
        );
        let (mut q, id) = qs();
        assert_eq!(
            q.answer(id, Kind::CameraCard, false, false).unwrap_err(),
            AnswerError::DiskGone
        );
        assert!(q.open().is_empty());
    }

    #[test]
    fn one_question_per_disk_in_order() {
        let (mut q, id) = qs();
        assert_eq!(q.ask("/dev/sda1", "x", 1, 0, Kind::Vault, Indicator::Empty), id);
        let id2 = q.ask("/dev/sdb1", "y", 1, 0, Kind::CameraCard, Indicator::SmallDisk);
        assert_eq!(q.open().iter().map(|x| x.id).collect::<Vec<_>>(), vec![id, id2]);
    }
}
