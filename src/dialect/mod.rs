pub mod mysql;
pub mod postgres;
pub mod sqlite;

use crate::error::{Result, RustyAlchemyError};
use crate::schema::DataType;

use self::mysql::MYSQL_DIALECT;
use self::postgres::POSTGRES_DIALECT;
use self::sqlite::SQLITE_DIALECT;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ConflictStyle {
    OnConflict,
    OnDuplicateKey,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DialectKind {
    Sqlite,
    Postgres,
    Mysql,
}

pub trait Dialect: Send + Sync {
    fn kind(&self) -> DialectKind;
    fn name(&self) -> &'static str;
    fn quote_ident(&self, ident: &str) -> String;
    fn placeholder(&self, index: usize) -> String;
    fn supports_returning(&self) -> bool;
    fn supports_ilike(&self) -> bool;
    fn concat_as_function(&self) -> bool;
    fn conflict_style(&self) -> ConflictStyle;
    fn offset_only_prefix(&self) -> &'static str;
    fn format_bool_literal(&self, val: bool) -> &'static str;
    fn column_type_sql(&self, dt: &DataType, single_pk: bool, single_pk_auto: bool) -> String;
}

pub fn get_dialect(name: Option<&str>) -> Result<&'static dyn Dialect> {
    match name.map(|s| s.to_ascii_lowercase()).as_deref() {
        None | Some("sqlite") => Ok(&SQLITE_DIALECT),
        Some("postgresql" | "postgres") => Ok(&POSTGRES_DIALECT),
        Some("mysql") => Ok(&MYSQL_DIALECT),
        Some(other) => Err(RustyAlchemyError::Argument(format!(
            "Unsupported SQL dialect '{other}'. Supported dialects: sqlite, postgresql, mysql"
        ))),
    }
}
