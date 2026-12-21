use super::{ConflictStyle, Dialect, DialectKind};
use crate::schema::DataType;

#[derive(Clone, Copy, Debug, Default)]
pub struct MysqlDialect;

pub static MYSQL_DIALECT: MysqlDialect = MysqlDialect;

impl Dialect for MysqlDialect {
    fn kind(&self) -> DialectKind {
        DialectKind::Mysql
    }

    fn name(&self) -> &'static str {
        "mysql"
    }

    fn quote_ident(&self, ident: &str) -> String {
        let escaped = ident.replace('`', "``");
        format!("`{escaped}`")
    }

    fn placeholder(&self, _index: usize) -> String {
        "?".to_string()
    }

    fn supports_returning(&self) -> bool {
        false
    }

    fn supports_ilike(&self) -> bool {
        false
    }

    fn concat_as_function(&self) -> bool {
        true
    }

    fn conflict_style(&self) -> ConflictStyle {
        ConflictStyle::OnDuplicateKey
    }

    fn offset_only_prefix(&self) -> &'static str {
        " LIMIT 18446744073709551615"
    }

    fn format_bool_literal(&self, val: bool) -> &'static str {
        if val {
            "1"
        } else {
            "0"
        }
    }

    fn column_type_sql(&self, dt: &DataType, _single_pk: bool, _single_pk_auto: bool) -> String {
        match dt {
            DataType::SmallInteger => "SMALLINT".to_string(),
            DataType::Integer => "INT".to_string(),
            DataType::BigInteger => "BIGINT".to_string(),
            DataType::String(Some(len)) => format!("VARCHAR({len})"),
            DataType::String(None) => "VARCHAR(255)".to_string(),
            DataType::Text => "TEXT".to_string(),
            DataType::Float => "DOUBLE".to_string(),
            DataType::Numeric => "DECIMAL(10, 2)".to_string(),
            DataType::Boolean => "TINYINT(1)".to_string(),
            DataType::DateTime => "DATETIME".to_string(),
            DataType::Date => "DATE".to_string(),
            DataType::Uuid => "CHAR(36)".to_string(),
            DataType::Json => "JSON".to_string(),
            DataType::Blob => "LONGBLOB".to_string(),
        }
    }
}
