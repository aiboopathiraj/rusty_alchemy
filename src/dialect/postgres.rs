use super::{ConflictStyle, Dialect, DialectKind};
use crate::schema::DataType;

#[derive(Clone, Copy, Debug, Default)]
pub struct PostgresDialect;

pub static POSTGRES_DIALECT: PostgresDialect = PostgresDialect;

impl Dialect for PostgresDialect {
    fn kind(&self) -> DialectKind {
        DialectKind::Postgres
    }

    fn name(&self) -> &'static str {
        "postgresql"
    }

    fn quote_ident(&self, ident: &str) -> String {
        let escaped = ident.replace('"', "\"\"");
        format!("\"{escaped}\"")
    }

    fn placeholder(&self, index: usize) -> String {
        format!("${index}")
    }

    fn supports_returning(&self) -> bool {
        true
    }

    fn supports_ilike(&self) -> bool {
        true
    }

    fn concat_as_function(&self) -> bool {
        false
    }

    fn conflict_style(&self) -> ConflictStyle {
        ConflictStyle::OnConflict
    }

    fn offset_only_prefix(&self) -> &'static str {
        ""
    }

    fn format_bool_literal(&self, val: bool) -> &'static str {
        if val {
            "TRUE"
        } else {
            "FALSE"
        }
    }

    fn column_type_sql(&self, dt: &DataType, single_pk: bool, single_pk_auto: bool) -> String {
        if single_pk && single_pk_auto {
            match dt {
                DataType::SmallInteger => return "SMALLSERIAL".to_string(),
                DataType::BigInteger => return "BIGSERIAL".to_string(),
                DataType::Integer => return "SERIAL".to_string(),
                _ => {}
            }
        }
        match dt {
            DataType::SmallInteger => "SMALLINT".to_string(),
            DataType::Integer => "INTEGER".to_string(),
            DataType::BigInteger => "BIGINT".to_string(),
            DataType::String(Some(len)) => format!("VARCHAR({len})"),
            DataType::String(None) | DataType::Text => "TEXT".to_string(),
            DataType::Float => "DOUBLE PRECISION".to_string(),
            DataType::Numeric => "NUMERIC".to_string(),
            DataType::Boolean => "BOOLEAN".to_string(),
            DataType::DateTime => "TIMESTAMP".to_string(),
            DataType::Date => "DATE".to_string(),
            DataType::Uuid => "UUID".to_string(),
            DataType::Json => "JSONB".to_string(),
            DataType::Blob => "BYTEA".to_string(),
        }
    }
}
