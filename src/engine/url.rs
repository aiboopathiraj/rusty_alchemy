use std::path::PathBuf;

use crate::error::{Result, RustyAlchemyError};

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum SqliteTarget {
    Memory,
    File(PathBuf),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DatabaseUrl {
    pub dialect: String,
    pub target: SqliteTarget,
    pub raw: String,
}

impl DatabaseUrl {
    pub fn parse(raw: &str) -> Result<Self> {
        let trimmed = raw.trim();
        if trimmed == ":memory:" {
            return Ok(Self {
                dialect: "sqlite".to_string(),
                target: SqliteTarget::Memory,
                raw: trimmed.to_string(),
            });
        }

        let Some((scheme, rest)) = trimmed.split_once("://") else {
            return Err(RustyAlchemyError::Argument(format!(
                "Invalid database URL '{raw}'. Expected format like 'sqlite:///:memory:' or 'sqlite:///app.db'."
            )));
        };

        let base_dialect = scheme.split('+').next().unwrap_or(scheme).to_lowercase();
        match base_dialect.as_str() {
            "sqlite" => Self::parse_sqlite(trimmed, rest),
            "postgres" | "postgresql" => Err(RustyAlchemyError::Argument(
                "PostgreSQL backend is not enabled in this SQLite-first build yet (planned for v0.2 via 'postgres' feature).".to_string(),
            )),
            other => Err(RustyAlchemyError::Argument(format!(
                "Unsupported database dialect '{other}' in URL '{raw}'. Supported: sqlite."
            ))),
        }
    }

    fn parse_sqlite(raw: &str, rest: &str) -> Result<Self> {
        let path_part = rest.split('?').next().unwrap_or(rest);
        if path_part.is_empty() || path_part == "/:memory:" || path_part == ":memory:" {
            return Ok(Self {
                dialect: "sqlite".to_string(),
                target: SqliteTarget::Memory,
                raw: raw.to_string(),
            });
        }

        // Handle:
        // - sqlite:///relative.db   -> rest = "/relative.db" -> relative path "relative.db"
        // - sqlite:////abs/path.db  -> rest = "//abs/path.db" -> absolute path "/abs/path.db"
        // - sqlite://relative.db    -> rest = "relative.db" -> relative path "relative.db"
        let normalized = if let Some(stripped) = path_part.strip_prefix('/') {
            stripped
        } else {
            path_part
        };

        if normalized.is_empty() || normalized == ":memory:" {
            return Ok(Self {
                dialect: "sqlite".to_string(),
                target: SqliteTarget::Memory,
                raw: raw.to_string(),
            });
        }

        Ok(Self {
            dialect: "sqlite".to_string(),
            target: SqliteTarget::File(PathBuf::from(normalized)),
            raw: raw.to_string(),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_memory_urls() {
        assert_eq!(
            DatabaseUrl::parse("sqlite:///:memory:").unwrap().target,
            SqliteTarget::Memory
        );
        assert_eq!(
            DatabaseUrl::parse("sqlite://").unwrap().target,
            SqliteTarget::Memory
        );
        assert_eq!(
            DatabaseUrl::parse(":memory:").unwrap().target,
            SqliteTarget::Memory
        );
    }

    #[test]
    fn parses_file_urls() {
        assert_eq!(
            DatabaseUrl::parse("sqlite:///app.db").unwrap().target,
            SqliteTarget::File(PathBuf::from("app.db"))
        );
        assert_eq!(
            DatabaseUrl::parse("sqlite:////tmp/app.db").unwrap().target,
            SqliteTarget::File(PathBuf::from("/tmp/app.db"))
        );
        assert_eq!(
            DatabaseUrl::parse("sqlite+aiosqlite:///:memory:")
                .unwrap()
                .target,
            SqliteTarget::Memory
        );
        assert_eq!(
            DatabaseUrl::parse("sqlite+aiosqlite:///async.db")
                .unwrap()
                .target,
            SqliteTarget::File(PathBuf::from("async.db"))
        );
    }

    #[test]
    fn rejects_invalid_and_unsupported_urls() {
        assert!(DatabaseUrl::parse("not-a-url").is_err());
        assert!(DatabaseUrl::parse("postgresql://localhost/db").is_err());
    }
}
