use crate::dialect::sqlite::SqliteDialect;
use crate::dialect::Dialect;
use crate::schema::{ColumnDef, Table};
use crate::value::SqlValue;

pub fn compile_create_table(table: &Table, checkfirst: bool) -> Vec<String> {
    let dialect = SqliteDialect;
    let cols = table.column_defs();
    let pk_cols: Vec<&ColumnDef> = cols.iter().filter(|c| c.primary_key).collect();
    let single_pk_auto = pk_cols.len() == 1
        && pk_cols[0].autoincrement
        && matches!(
            pk_cols[0].data_type,
            crate::schema::DataType::Integer | crate::schema::DataType::BigInteger
        );

    let mut defs = Vec::with_capacity(cols.len() + 1);
    let mut index_stmts = Vec::new();

    for col in &cols {
        let mut line = format!(
            "{} {}",
            dialect.quote_ident(&col.name),
            col.data_type.to_sqlite_sql()
        );

        if col.primary_key && pk_cols.len() == 1 {
            line.push_str(" PRIMARY KEY");
            if single_pk_auto {
                line.push_str(" AUTOINCREMENT");
            }
        }

        if !col.nullable && !(col.primary_key && pk_cols.len() == 1) {
            line.push_str(" NOT NULL");
        }

        if col.unique && !(col.primary_key && pk_cols.len() == 1) {
            line.push_str(" UNIQUE");
        }

        if let Some(sd) = &col.server_default {
            line.push_str(&format!(" DEFAULT ({sd})"));
        } else if let Some(def) = &col.default {
            if let Some(lit) = format_default_literal(def) {
                line.push_str(&format!(" DEFAULT {lit}"));
            }
        }

        if let Some(fk) = &col.foreign_key {
            if let Some((ref_table, ref_col)) = fk.target_parts() {
                line.push_str(&format!(
                    " REFERENCES {} ({})",
                    dialect.quote_ident(ref_table),
                    dialect.quote_ident(ref_col)
                ));
                if let Some(ondelete) = &fk.ondelete {
                    line.push_str(&format!(" ON DELETE {ondelete}"));
                }
                if let Some(onupdate) = &fk.onupdate {
                    line.push_str(&format!(" ON UPDATE {onupdate}"));
                }
            }
        }

        defs.push(line);

        if col.index && !col.unique && !col.primary_key {
            let idx_name = format!("ix_{}_{}", table.name(), col.name);
            let if_ne = if checkfirst { "IF NOT EXISTS " } else { "" };
            index_stmts.push(format!(
                "CREATE INDEX {if_ne}{} ON {} ({})",
                dialect.quote_ident(&idx_name),
                dialect.quote_ident(table.name()),
                dialect.quote_ident(&col.name)
            ));
        }
    }

    if pk_cols.len() > 1 {
        let pk_names: Vec<String> = pk_cols
            .iter()
            .map(|c| dialect.quote_ident(&c.name))
            .collect();
        defs.push(format!("PRIMARY KEY ({})", pk_names.join(", ")));
    }

    let if_ne = if checkfirst { "IF NOT EXISTS " } else { "" };
    let create_sql = format!(
        "CREATE TABLE {if_ne}{} (\n  {}\n)",
        dialect.quote_ident(table.name()),
        defs.join(",\n  ")
    );

    let mut out = vec![create_sql];
    out.extend(index_stmts);
    out
}

pub fn compile_drop_table(table: &Table, checkfirst: bool) -> String {
    let dialect = SqliteDialect;
    let if_ex = if checkfirst { "IF EXISTS " } else { "" };
    format!("DROP TABLE {if_ex}{}", dialect.quote_ident(table.name()))
}

fn format_default_literal(val: &SqlValue) -> Option<String> {
    match val {
        SqlValue::Null => Some("NULL".to_string()),
        SqlValue::Bool(b) => Some(if *b { "1" } else { "0" }.to_string()),
        SqlValue::Integer(i) => Some(i.to_string()),
        SqlValue::Real(f) => Some(f.to_string()),
        SqlValue::Text(s) => Some(format!("'{}'", s.replace('\'', "''"))),
        SqlValue::Blob(_) => None,
    }
}

#[cfg(test)]
mod tests {
    use std::sync::Arc;

    use parking_lot::RwLock;

    use super::*;
    use crate::schema::{Column, DataType, ForeignKey, TableDef};

    #[test]
    fn generates_create_table_with_fk_and_index() {
        let id_col = Column {
            def: Arc::new(RwLock::new(ColumnDef {
                name: "id".into(),
                data_type: DataType::Integer,
                primary_key: true,
                autoincrement: true,
                nullable: false,
                unique: false,
                index: false,
                default: None,
                server_default: None,
                foreign_key: None,
                table_name: Some("posts".into()),
                table_def: None,
            })),
        };
        let user_col = Column {
            def: Arc::new(RwLock::new(ColumnDef {
                name: "user_id".into(),
                data_type: DataType::Integer,
                primary_key: false,
                autoincrement: false,
                nullable: false,
                unique: false,
                index: true,
                default: None,
                server_default: None,
                foreign_key: Some(ForeignKey {
                    target: "users.id".into(),
                    ondelete: Some("CASCADE".into()),
                    onupdate: None,
                }),
                table_name: Some("posts".into()),
                table_def: None,
            })),
        };
        let table = Table {
            inner: Arc::new(TableDef {
                name: "posts".into(),
                columns: vec![id_col, user_col],
            }),
        };

        let stmts = compile_create_table(&table, true);
        assert_eq!(stmts.len(), 2);
        assert!(stmts[0].contains("\"id\" INTEGER PRIMARY KEY AUTOINCREMENT"));
        assert!(stmts[0].contains("REFERENCES \"users\" (\"id\") ON DELETE CASCADE"));
        assert!(stmts[1].contains("CREATE INDEX IF NOT EXISTS \"ix_posts_user_id\""));
    }
}
