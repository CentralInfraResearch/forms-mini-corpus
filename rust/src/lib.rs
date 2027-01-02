//! The corpus: the Rust side of the extracted operations.
pub mod access;
pub mod canonical;
pub mod node;
pub mod numeric_profile;

/// The only refusal of this corpus.
#[derive(Debug)]
pub enum Error {
    Profile(String),
}

pub use canonical::*;
pub use node::*;
pub use numeric_profile::*;
