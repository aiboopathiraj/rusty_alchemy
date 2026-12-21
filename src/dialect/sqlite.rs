use super::{ConflictStyle, Dialect, DialectKind};
use crate::schema::DataType;

#[derive(Clone, Copy, Debug, Default)]
pub struct SqliteDialect;

pub static SQLITE_DIALECT: SqliteDialect = SqliteDialect;

impl Dialect for SqliteDialect {
    fn kind(&self) -> DialectKind {
        DialectKind::Sqlite
    }

    fn name(&self) -> &'static str {
        "sqlite"
    }

    fn quote_ident(&self, ident: &str) -> String {
        let escaped = ident.replace('"', "\"\"");
        format!("\"{escaped}\"")
    }

    fn placeholder(&self, _index: usize) -> String {
        "?".to_string()
    }

    fn supports_returning(&self) -> bool {
        true
    }

    fn supports_ilike(&self) -> bool {
        false
    }

    fn concat_as_function(&self) -> bool {
        false
    }

    fn conflict_style(&self) -> ConflictStyle {
        ConflictStyle::OnConflict
    }

    fn offset_only_prefix(&self) -> &'static str {
        " LIMIT -1"
    }

    fn format_bool_literal(&self, val: bool) -> &'static str {
        if val {
            "1"
        } else {
            "0"
        }
    }

    fn column_type_sql(&self, dt: &DataType, _single_pk: bool, _single_pk_auto: bool) -> String {
        dt.to_sqlite_sql().to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quotes_identifiers_safely() {
        let d = SqliteDialect;
        assert_eq!(d.quote_ident("users"), "\"users\"");
        assert_eq!(d.quote_ident("a\"b"), "\"a\"\"b\"");
        assert_eq!(d.placeholder(1), "?");
    }
}
