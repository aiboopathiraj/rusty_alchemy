use std::collections::HashSet;

use crate::dialect::sqlite::SqliteDialect;
use crate::dialect::{ConflictStyle, Dialect, DialectKind};
use crate::error::{Result, RustyAlchemyError};
use crate::sql::cache::SqlCompileCache;
use crate::sql::stmt::{
    Delete, Insert, JoinTarget, OnConflictAction, OnConflictSpec, Select, Update,
};
use crate::sql::{BinaryOp, ExprNode, OrderDir, UnaryOp};
use crate::value::SqlValue;

#[derive(Clone, Debug)]
pub struct CompiledSql {
    pub sql: String,
    pub params: Vec<SqlValue>,
}

pub fn compile_select_cached(
    stmt: &Select,
    cache: Option<&SqlCompileCache>,
) -> Result<CompiledSql> {
    compile_select_cached_for(stmt, cache, &SqliteDialect)
}

pub fn compile_select_cached_for(
    stmt: &Select,
    cache: Option<&SqlCompileCache>,
    dialect: &dyn Dialect,
) -> Result<CompiledSql> {
    if let Some(c) = cache {
        let mut key = String::with_capacity(128);
        key.push_str(dialect.name());
        key.push('|');
        let mut params = Vec::new();
        fingerprint_select(stmt, &mut key, &mut params);
        if let Some(sql) = c.get(&key) {
            return Ok(CompiledSql { sql, params });
        }
        let compiled = compile_select_uncached_for(stmt, dialect)?;
        c.insert(key, compiled.sql.clone());
        return Ok(compiled);
    }
    compile_select_uncached_for(stmt, dialect)
}

pub fn compile_insert_cached(
    stmt: &Insert,
    cache: Option<&SqlCompileCache>,
) -> Result<CompiledSql> {
    compile_insert_cached_for(stmt, cache, &SqliteDialect)
}

pub fn compile_insert_cached_for(
    stmt: &Insert,
    cache: Option<&SqlCompileCache>,
    dialect: &dyn Dialect,
) -> Result<CompiledSql> {
    if let Some(c) = cache {
        let mut key = String::with_capacity(96);
        key.push_str(dialect.name());
        key.push('|');
        let mut params = Vec::new();
        fingerprint_insert(stmt, &mut key, &mut params);
        if let Some(sql) = c.get(&key) {
            return Ok(CompiledSql { sql, params });
        }
        let compiled = compile_insert_uncached_for(stmt, dialect)?;
        c.insert(key, compiled.sql.clone());
        return Ok(compiled);
    }
    compile_insert_uncached_for(stmt, dialect)
}

pub fn compile_update_cached(
    stmt: &Update,
    cache: Option<&SqlCompileCache>,
) -> Result<CompiledSql> {
    compile_update_cached_for(stmt, cache, &SqliteDialect)
}

pub fn compile_update_cached_for(
    stmt: &Update,
    cache: Option<&SqlCompileCache>,
    dialect: &dyn Dialect,
) -> Result<CompiledSql> {
    if let Some(c) = cache {
        let mut key = String::with_capacity(96);
        key.push_str(dialect.name());
        key.push('|');
        let mut params = Vec::new();
        fingerprint_update(stmt, &mut key, &mut params);
        if let Some(sql) = c.get(&key) {
            return Ok(CompiledSql { sql, params });
        }
        let compiled = compile_update_uncached_for(stmt, dialect)?;
        c.insert(key, compiled.sql.clone());
        return Ok(compiled);
    }
    compile_update_uncached_for(stmt, dialect)
}

pub fn compile_delete_cached(
    stmt: &Delete,
    cache: Option<&SqlCompileCache>,
) -> Result<CompiledSql> {
    compile_delete_cached_for(stmt, cache, &SqliteDialect)
}

pub fn compile_delete_cached_for(
    stmt: &Delete,
    cache: Option<&SqlCompileCache>,
    dialect: &dyn Dialect,
) -> Result<CompiledSql> {
    if let Some(c) = cache {
        let mut key = String::with_capacity(96);
        key.push_str(dialect.name());
        key.push('|');
        let mut params = Vec::new();
        fingerprint_delete(stmt, &mut key, &mut params);
        if let Some(sql) = c.get(&key) {
            return Ok(CompiledSql { sql, params });
        }
        let compiled = compile_delete_uncached_for(stmt, dialect)?;
        c.insert(key, compiled.sql.clone());
        return Ok(compiled);
    }
    compile_delete_uncached_for(stmt, dialect)
}

fn compile_select_core(
    dialect: &dyn Dialect,
    stmt: &Select,
    sql: &mut String,
    params: &mut Vec<SqlValue>,
    include_tail_clauses: bool,
) {
    sql.push_str("SELECT ");
    if stmt.distinct {
        sql.push_str("DISTINCT ");
    }
    for (idx, col) in stmt.columns.iter().enumerate() {
        if idx > 0 {
            sql.push_str(", ");
        }
        write_expr(dialect, col, sql, params);
    }

    // Build FROM items from explicit from_tables/from_ctes, or infer from columns/where
    let mut from_items: Vec<(String, Option<String>)> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();

    for tr in &stmt.from_tables {
        let eff = tr.effective_name().to_string();
        if seen.insert(eff) {
            from_items.push((tr.table.name().to_string(), tr.alias.clone()));
        }
    }
    for cte_name in &stmt.from_ctes {
        if seen.insert(cte_name.clone()) {
            from_items.push((cte_name.clone(), None));
        }
    }

    if from_items.is_empty() {
        let joined_names: HashSet<&str> = stmt
            .joins
            .iter()
            .map(|j| j.target.effective_name())
            .collect();
        for tr in &stmt.referenced_tables {
            let eff = tr.effective_name().to_string();
            if !joined_names.contains(eff.as_str()) && seen.insert(eff) {
                from_items.push((tr.table.name().to_string(), tr.alias.clone()));
            }
        }
        if from_items.is_empty() {
            let mut inferred = Vec::new();
            for c in &stmt.columns {
                collect_expr_tables(c, &mut inferred);
            }
            for w in &stmt.where_clauses {
                collect_expr_tables(w, &mut inferred);
            }
            for name in inferred {
                if !joined_names.contains(name.as_str()) && seen.insert(name.clone()) {
                    from_items.push((name, None));
                }
            }
        }
    }

    if !from_items.is_empty() {
        sql.push_str(" FROM ");
        for (idx, (name, alias)) in from_items.iter().enumerate() {
            if idx > 0 {
                sql.push_str(", ");
            }
            sql.push_str(&dialect.quote_ident(name));
            if let Some(a) = alias {
                sql.push_str(" AS ");
                sql.push_str(&dialect.quote_ident(a));
            }
        }
    }

    for join in &stmt.joins {
        if join.is_outer {
            sql.push_str(" LEFT OUTER JOIN ");
        } else {
            sql.push_str(" INNER JOIN ");
        }
        match &join.target {
            JoinTarget::Table(tr) => {
                sql.push_str(&dialect.quote_ident(tr.table.name()));
                if let Some(a) = &tr.alias {
                    sql.push_str(" AS ");
                    sql.push_str(&dialect.quote_ident(a));
                }
            }
            JoinTarget::Cte(c) => {
                sql.push_str(&dialect.quote_ident(&c.name));
            }
        }
        sql.push_str(" ON ");
        write_expr(dialect, &join.on_clause, sql, params);
    }

    if !stmt.where_clauses.is_empty() {
        sql.push_str(" WHERE ");
        for (idx, w) in stmt.where_clauses.iter().enumerate() {
            if idx > 0 {
                sql.push_str(" AND ");
            }
            if stmt.where_clauses.len() > 1 && needs_parens(w) {
                sql.push('(');
                write_expr(dialect, w, sql, params);
                sql.push(')');
            } else {
                write_expr(dialect, w, sql, params);
            }
        }
    }

    if !stmt.group_by.is_empty() {
        sql.push_str(" GROUP BY ");
        for (idx, g) in stmt.group_by.iter().enumerate() {
            if idx > 0 {
                sql.push_str(", ");
            }
            write_expr(dialect, g, sql, params);
        }
    }

    if !stmt.having.is_empty() {
        sql.push_str(" HAVING ");
        for (idx, h) in stmt.having.iter().enumerate() {
            if idx > 0 {
                sql.push_str(" AND ");
            }
            write_expr(dialect, h, sql, params);
        }
    }

    if include_tail_clauses {
        if !stmt.order_by.is_empty() {
            sql.push_str(" ORDER BY ");
            for (idx, o) in stmt.order_by.iter().enumerate() {
                if idx > 0 {
                    sql.push_str(", ");
                }
                write_expr(dialect, o, sql, params);
            }
        }

        if let Some(limit) = stmt.limit {
            sql.push_str(" LIMIT ");
            sql.push_str(&dialect.placeholder(params.len() + 1));
            params.push(SqlValue::Integer(limit));
        }

        if let Some(offset) = stmt.offset {
            if stmt.limit.is_none() {
                sql.push_str(dialect.offset_only_prefix());
            }
            sql.push_str(" OFFSET ");
            sql.push_str(&dialect.placeholder(params.len() + 1));
            params.push(SqlValue::Integer(offset));
        }
    }
}

fn compile_select_into(
    stmt: &Select,
    dialect: &dyn Dialect,
    sql: &mut String,
    params: &mut Vec<SqlValue>,
) {
    if !stmt.ctes.is_empty() {
        sql.push_str("WITH ");
        for (idx, cte) in stmt.ctes.iter().enumerate() {
            if idx > 0 {
                sql.push_str(", ");
            }
            sql.push_str(&dialect.quote_ident(&cte.name));
            sql.push_str(" AS (");
            if let Some(ast) = &cte.ast {
                compile_select_into(ast, dialect, sql, params);
            } else {
                sql.push_str(&cte.sql);
                params.extend(cte.params.iter().cloned());
            }
            sql.push(')');
        }
        sql.push(' ');
    }

    if stmt.unions.is_empty() {
        compile_select_core(dialect, stmt, sql, params, true);
    } else {
        compile_select_core(dialect, stmt, sql, params, false);
        for (is_all, other) in &stmt.unions {
            sql.push_str(if *is_all { " UNION ALL " } else { " UNION " });
            compile_select_core(dialect, other, sql, params, true);
        }
        if !stmt.order_by.is_empty() {
            sql.push_str(" ORDER BY ");
            for (idx, o) in stmt.order_by.iter().enumerate() {
                if idx > 0 {
                    sql.push_str(", ");
                }
                write_expr(dialect, o, sql, params);
            }
        }
        if let Some(limit) = stmt.limit {
            sql.push_str(" LIMIT ");
            sql.push_str(&dialect.placeholder(params.len() + 1));
            params.push(SqlValue::Integer(limit));
        }
        if let Some(offset) = stmt.offset {
            if stmt.limit.is_none() {
                sql.push_str(dialect.offset_only_prefix());
            }
            sql.push_str(" OFFSET ");
            sql.push_str(&dialect.placeholder(params.len() + 1));
            params.push(SqlValue::Integer(offset));
        }
    }
}

fn compile_select_uncached_for(stmt: &Select, dialect: &dyn Dialect) -> Result<CompiledSql> {
    let mut sql = String::with_capacity(128);
    let mut params = Vec::new();
    compile_select_into(stmt, dialect, &mut sql, &mut params);
    Ok(CompiledSql { sql, params })
}

fn compile_insert_uncached_for(stmt: &Insert, dialect: &dyn Dialect) -> Result<CompiledSql> {
    let pairs = stmt.values.as_ref().ok_or_else(|| {
        RustyAlchemyError::Argument(
            "Insert statement has no values(); pass values(...) or execute(insert(table), rows)"
                .to_string(),
        )
    })?;

    let mut sql = String::with_capacity(128);
    let mut params = Vec::with_capacity(pairs.len());

    sql.push_str("INSERT INTO ");
    sql.push_str(&dialect.quote_ident(stmt.table.name()));

    if pairs.is_empty() {
        sql.push_str(" DEFAULT VALUES");
    } else {
        sql.push_str(" (");
        for (idx, (col, _)) in pairs.iter().enumerate() {
            if idx > 0 {
                sql.push_str(", ");
            }
            sql.push_str(&dialect.quote_ident(col));
        }
        sql.push_str(") VALUES (");
        for (idx, (_, val_expr)) in pairs.iter().enumerate() {
            if idx > 0 {
                sql.push_str(", ");
            }
            write_expr(dialect, val_expr, &mut sql, &mut params);
        }
        sql.push(')');
    }

    if let Some(oc) = &stmt.on_conflict {
        let fallback_col = stmt
            .table
            .inner
            .columns
            .first()
            .map(|c| c.name())
            .unwrap_or_else(|| "id".to_string());
        append_on_conflict(dialect, &fallback_col, oc, &mut sql, &mut params);
    }
    append_returning(dialect, &stmt.returning, &mut sql, &mut params);
    Ok(CompiledSql { sql, params })
}

pub fn compile_insert_batch_sql(
    table: &crate::schema::Table,
    col_names: &[String],
    returning: &[ExprNode],
    on_conflict: Option<&OnConflictSpec>,
) -> (String, Vec<SqlValue>) {
    compile_insert_batch_sql_for(table, col_names, returning, on_conflict, &SqliteDialect)
}

pub fn compile_insert_batch_sql_for(
    table: &crate::schema::Table,
    col_names: &[String],
    returning: &[ExprNode],
    on_conflict: Option<&OnConflictSpec>,
    dialect: &dyn Dialect,
) -> (String, Vec<SqlValue>) {
    let mut sql = String::with_capacity(128);
    sql.push_str("INSERT INTO ");
    sql.push_str(&dialect.quote_ident(table.name()));
    if col_names.is_empty() {
        sql.push_str(" DEFAULT VALUES");
    } else {
        sql.push_str(" (");
        for (idx, col) in col_names.iter().enumerate() {
            if idx > 0 {
                sql.push_str(", ");
            }
            sql.push_str(&dialect.quote_ident(col));
        }
        sql.push_str(") VALUES (");
        for idx in 0..col_names.len() {
            if idx > 0 {
                sql.push_str(", ");
            }
            sql.push_str(&dialect.placeholder(idx + 1));
        }
        sql.push(')');
    }
    let mut tail_params = Vec::new();
    if let Some(oc) = on_conflict {
        let fallback_col = table
            .inner
            .columns
            .first()
            .map(|c| c.name())
            .unwrap_or_else(|| "id".to_string());
        append_on_conflict(dialect, &fallback_col, oc, &mut sql, &mut tail_params);
    }
    append_returning(dialect, returning, &mut sql, &mut tail_params);
    (sql, tail_params)
}

fn append_on_conflict(
    dialect: &dyn Dialect,
    fallback_col: &str,
    oc: &OnConflictSpec,
    sql: &mut String,
    params: &mut Vec<SqlValue>,
) {
    if dialect.conflict_style() == ConflictStyle::OnDuplicateKey {
        match &oc.action {
            OnConflictAction::DoNothing => {
                let target = oc
                    .index_elements
                    .first()
                    .map(|s| s.as_str())
                    .unwrap_or(fallback_col);
                let q = dialect.quote_ident(target);
                sql.push_str(&format!(" ON DUPLICATE KEY UPDATE {q} = {q}"));
            }
            OnConflictAction::DoUpdate { set_clauses, .. } => {
                sql.push_str(" ON DUPLICATE KEY UPDATE ");
                for (idx, (col, expr)) in set_clauses.iter().enumerate() {
                    if idx > 0 {
                        sql.push_str(", ");
                    }
                    sql.push_str(&dialect.quote_ident(col));
                    sql.push_str(" = ");
                    match expr {
                        ExprNode::Column(c) if c.table.as_deref() == Some("excluded") => {
                            sql.push_str("VALUES(");
                            sql.push_str(&dialect.quote_ident(&c.column));
                            sql.push(')');
                        }
                        _ => write_expr(dialect, expr, sql, params),
                    }
                }
            }
        }
        return;
    }

    sql.push_str(" ON CONFLICT");
    if !oc.index_elements.is_empty() {
        sql.push_str(" (");
        for (idx, col) in oc.index_elements.iter().enumerate() {
            if idx > 0 {
                sql.push_str(", ");
            }
            sql.push_str(&dialect.quote_ident(col));
        }
        sql.push(')');
    }
    match &oc.action {
        OnConflictAction::DoNothing => sql.push_str(" DO NOTHING"),
        OnConflictAction::DoUpdate {
            set_clauses,
            where_clauses,
        } => {
            sql.push_str(" DO UPDATE SET ");
            for (idx, (col, expr)) in set_clauses.iter().enumerate() {
                if idx > 0 {
                    sql.push_str(", ");
                }
                sql.push_str(&dialect.quote_ident(col));
                sql.push_str(" = ");
                write_expr(dialect, expr, sql, params);
            }
            if !where_clauses.is_empty() {
                sql.push_str(" WHERE ");
                for (idx, w) in where_clauses.iter().enumerate() {
                    if idx > 0 {
                        sql.push_str(" AND ");
                    }
                    write_expr(dialect, w, sql, params);
                }
            }
        }
    }
}

fn compile_update_uncached_for(stmt: &Update, dialect: &dyn Dialect) -> Result<CompiledSql> {
    if stmt.values.is_empty() {
        return Err(RustyAlchemyError::Argument(
            "Update statement requires at least one column in .values(...)".to_string(),
        ));
    }
    let mut sql = String::with_capacity(128);
    let mut params = Vec::new();

    sql.push_str("UPDATE ");
    sql.push_str(&dialect.quote_ident(stmt.table.name()));
    sql.push_str(" SET ");

    for (idx, (col, val_expr)) in stmt.values.iter().enumerate() {
        if idx > 0 {
            sql.push_str(", ");
        }
        sql.push_str(&dialect.quote_ident(col));
        sql.push_str(" = ");
        write_expr(dialect, val_expr, &mut sql, &mut params);
    }

    if !stmt.where_clauses.is_empty() {
        sql.push_str(" WHERE ");
        for (idx, w) in stmt.where_clauses.iter().enumerate() {
            if idx > 0 {
                sql.push_str(" AND ");
            }
            write_expr(dialect, w, &mut sql, &mut params);
        }
    }

    append_returning(dialect, &stmt.returning, &mut sql, &mut params);
    Ok(CompiledSql { sql, params })
}

fn compile_delete_uncached_for(stmt: &Delete, dialect: &dyn Dialect) -> Result<CompiledSql> {
    let mut sql = String::with_capacity(96);
    let mut params = Vec::new();

    sql.push_str("DELETE FROM ");
    sql.push_str(&dialect.quote_ident(stmt.table.name()));

    if !stmt.where_clauses.is_empty() {
        sql.push_str(" WHERE ");
        for (idx, w) in stmt.where_clauses.iter().enumerate() {
            if idx > 0 {
                sql.push_str(" AND ");
            }
            write_expr(dialect, w, &mut sql, &mut params);
        }
    }

    append_returning(dialect, &stmt.returning, &mut sql, &mut params);
    Ok(CompiledSql { sql, params })
}

fn append_returning(
    dialect: &dyn Dialect,
    returning: &[ExprNode],
    sql: &mut String,
    params: &mut Vec<SqlValue>,
) {
    if !returning.is_empty() && dialect.supports_returning() {
        sql.push_str(" RETURNING ");
        for (idx, col) in returning.iter().enumerate() {
            if idx > 0 {
                sql.push_str(", ");
            }
            write_expr(dialect, col, sql, params);
        }
    }
}

fn write_expr(
    dialect: &dyn Dialect,
    node: &ExprNode,
    sql: &mut String,
    params: &mut Vec<SqlValue>,
) {
    match node {
        ExprNode::Column(c) => {
            if let Some(t) = &c.table {
                if dialect.kind() == DialectKind::Postgres && t == "excluded" {
                    sql.push_str("EXCLUDED.");
                } else {
                    sql.push_str(&dialect.quote_ident(t));
                    sql.push('.');
                }
            }
            sql.push_str(&dialect.quote_ident(&c.column));
        }
        ExprNode::Literal(val) => {
            sql.push_str(&dialect.placeholder(params.len() + 1));
            params.push(val.clone());
        }
        ExprNode::Binary { left, op, right } => {
            if *op == BinaryOp::Concat && dialect.concat_as_function() {
                sql.push_str("CONCAT(");
                write_expr(dialect, left, sql, params);
                sql.push_str(", ");
                write_expr(dialect, right, sql, params);
                sql.push(')');
                return;
            }
            let wrap_l = matches!(
                left.as_ref(),
                ExprNode::Binary {
                    op: BinaryOp::Or | BinaryOp::And,
                    ..
                }
            ) && matches!(op, BinaryOp::And | BinaryOp::Or);
            let wrap_r = matches!(
                right.as_ref(),
                ExprNode::Binary {
                    op: BinaryOp::Or | BinaryOp::And,
                    ..
                }
            ) && matches!(op, BinaryOp::And | BinaryOp::Or);

            if wrap_l {
                sql.push('(');
            }
            write_expr(dialect, left, sql, params);
            if wrap_l {
                sql.push(')');
            }

            sql.push(' ');
            sql.push_str(op.as_sql());
            sql.push(' ');

            if wrap_r {
                sql.push('(');
            }
            write_expr(dialect, right, sql, params);
            if wrap_r {
                sql.push(')');
            }
        }
        ExprNode::Unary { op, expr } => match op {
            UnaryOp::Not => {
                sql.push_str("NOT (");
                write_expr(dialect, expr, sql, params);
                sql.push(')');
            }
            UnaryOp::IsNull => {
                write_expr(dialect, expr, sql, params);
                sql.push_str(" IS NULL");
            }
            UnaryOp::IsNotNull => {
                write_expr(dialect, expr, sql, params);
                sql.push_str(" IS NOT NULL");
            }
        },
        ExprNode::InList {
            expr,
            items,
            negated,
        } => {
            if items.is_empty() {
                sql.push_str(if *negated { "1 = 1" } else { "1 != 1" });
            } else {
                write_expr(dialect, expr, sql, params);
                sql.push_str(if *negated { " NOT IN (" } else { " IN (" });
                for (idx, item) in items.iter().enumerate() {
                    if idx > 0 {
                        sql.push_str(", ");
                    }
                    write_expr(dialect, item, sql, params);
                }
                sql.push(')');
            }
        }
        ExprNode::Between { expr, low, high } => {
            write_expr(dialect, expr, sql, params);
            sql.push_str(" BETWEEN ");
            write_expr(dialect, low, sql, params);
            sql.push_str(" AND ");
            write_expr(dialect, high, sql, params);
        }
        ExprNode::LikeEscape {
            expr,
            pattern,
            escape,
            negated,
        } => {
            write_expr(dialect, expr, sql, params);
            sql.push_str(if *negated { " NOT LIKE " } else { " LIKE " });
            write_expr(dialect, pattern, sql, params);
            sql.push_str(&format!(" ESCAPE '{escape}'"));
        }
        ExprNode::ILike { expr, pattern } => {
            if dialect.supports_ilike() {
                write_expr(dialect, expr, sql, params);
                sql.push_str(" ILIKE ");
                write_expr(dialect, pattern, sql, params);
            } else {
                sql.push_str("LOWER(");
                write_expr(dialect, expr, sql, params);
                sql.push_str(") LIKE LOWER(");
                write_expr(dialect, pattern, sql, params);
                sql.push(')');
            }
        }
        ExprNode::Function {
            name,
            args,
            distinct,
        } => {
            sql.push_str(name);
            sql.push('(');
            if args.is_empty() && name == "COUNT" {
                sql.push('*');
            } else {
                if *distinct {
                    sql.push_str("DISTINCT ");
                }
                for (idx, arg) in args.iter().enumerate() {
                    if idx > 0 {
                        sql.push_str(", ");
                    }
                    write_expr(dialect, arg, sql, params);
                }
            }
            sql.push(')');
        }
        ExprNode::OrderBy { expr, dir } => {
            write_expr(dialect, expr, sql, params);
            match dir {
                OrderDir::Asc => sql.push_str(" ASC"),
                OrderDir::Desc => sql.push_str(" DESC"),
            }
        }
        ExprNode::Alias { expr, alias } => {
            write_expr(dialect, expr, sql, params);
            sql.push_str(" AS ");
            sql.push_str(&dialect.quote_ident(alias));
        }
        ExprNode::Case { whens, else_expr } => {
            sql.push_str("CASE");
            for (cond, val) in whens {
                sql.push_str(" WHEN ");
                write_expr(dialect, cond, sql, params);
                sql.push_str(" THEN ");
                write_expr(dialect, val, sql, params);
            }
            if let Some(e) = else_expr {
                sql.push_str(" ELSE ");
                write_expr(dialect, e, sql, params);
            }
            sql.push_str(" END");
        }
        ExprNode::Cast { expr, sql_type } => {
            sql.push_str("CAST(");
            write_expr(dialect, expr, sql, params);
            sql.push_str(" AS ");
            sql.push_str(sql_type);
            sql.push(')');
        }
        ExprNode::Distinct(expr) => {
            sql.push_str("DISTINCT ");
            write_expr(dialect, expr, sql, params);
        }
        ExprNode::Subquery {
            sql: sub_sql,
            params: sub_params,
        } => {
            sql.push('(');
            sql.push_str(sub_sql);
            sql.push(')');
            params.extend(sub_params.iter().cloned());
        }
        ExprNode::InSubquery {
            expr,
            sql: sub_sql,
            params: sub_params,
            negated,
        } => {
            write_expr(dialect, expr, sql, params);
            sql.push_str(if *negated { " NOT IN (" } else { " IN (" });
            sql.push_str(sub_sql);
            sql.push(')');
            params.extend(sub_params.iter().cloned());
        }
        ExprNode::Exists {
            sql: sub_sql,
            params: sub_params,
        } => {
            sql.push_str("EXISTS (");
            sql.push_str(sub_sql);
            sql.push(')');
            params.extend(sub_params.iter().cloned());
        }
        ExprNode::Window {
            func,
            partition_by,
            order_by,
        } => {
            write_expr(dialect, func, sql, params);
            sql.push_str(" OVER (");
            if !partition_by.is_empty() {
                sql.push_str("PARTITION BY ");
                for (idx, p) in partition_by.iter().enumerate() {
                    if idx > 0 {
                        sql.push_str(", ");
                    }
                    write_expr(dialect, p, sql, params);
                }
            }
            if !order_by.is_empty() {
                if !partition_by.is_empty() {
                    sql.push(' ');
                }
                sql.push_str("ORDER BY ");
                for (idx, o) in order_by.iter().enumerate() {
                    if idx > 0 {
                        sql.push_str(", ");
                    }
                    write_expr(dialect, o, sql, params);
                }
            }
            sql.push(')');
        }
        ExprNode::Raw(raw) => {
            sql.push_str(raw);
        }
    }
}

fn needs_parens(node: &ExprNode) -> bool {
    matches!(
        node,
        ExprNode::Binary {
            op: BinaryOp::Or,
            ..
        }
    )
}

fn collect_expr_tables(node: &ExprNode, out: &mut Vec<String>) {
    match node {
        ExprNode::Column(c) => {
            if let Some(t) = &c.table {
                out.push(t.clone());
            }
        }
        ExprNode::Binary { left, right, .. } => {
            collect_expr_tables(left, out);
            collect_expr_tables(right, out);
        }
        ExprNode::Unary { expr, .. }
        | ExprNode::OrderBy { expr, .. }
        | ExprNode::Alias { expr, .. }
        | ExprNode::Distinct(expr)
        | ExprNode::Cast { expr, .. } => collect_expr_tables(expr, out),
        ExprNode::Case { whens, else_expr } => {
            for (c, v) in whens {
                collect_expr_tables(c, out);
                collect_expr_tables(v, out);
            }
            if let Some(e) = else_expr {
                collect_expr_tables(e, out);
            }
        }
        ExprNode::InSubquery { expr, .. } => collect_expr_tables(expr, out),
        ExprNode::Window {
            func,
            partition_by,
            order_by,
        } => {
            collect_expr_tables(func, out);
            for p in partition_by {
                collect_expr_tables(p, out);
            }
            for o in order_by {
                collect_expr_tables(o, out);
            }
        }
        ExprNode::Subquery { .. } | ExprNode::Exists { .. } => {}
        ExprNode::InList { expr, items, .. } => {
            collect_expr_tables(expr, out);
            for i in items {
                collect_expr_tables(i, out);
            }
        }
        ExprNode::Between { expr, low, high } => {
            collect_expr_tables(expr, out);
            collect_expr_tables(low, out);
            collect_expr_tables(high, out);
        }
        ExprNode::LikeEscape { expr, pattern, .. } | ExprNode::ILike { expr, pattern } => {
            collect_expr_tables(expr, out);
            collect_expr_tables(pattern, out);
        }
        ExprNode::Function { args, .. } => {
            for a in args {
                collect_expr_tables(a, out);
            }
        }
        ExprNode::Literal(_) | ExprNode::Raw(_) => {}
    }
}

fn fingerprint_expr(node: &ExprNode, key: &mut String, params: &mut Vec<SqlValue>) {
    match node {
        ExprNode::Column(c) => {
            key.push('C');
            if let Some(t) = &c.table {
                key.push_str(t);
                key.push('.');
            }
            key.push_str(&c.column);
            key.push(';');
        }
        ExprNode::Literal(v) => {
            key.push('P');
            params.push(v.clone());
        }
        ExprNode::Binary { left, op, right } => {
            key.push('B');
            key.push_str(op.as_sql());
            key.push('(');
            fingerprint_expr(left, key, params);
            key.push(',');
            fingerprint_expr(right, key, params);
            key.push(')');
        }
        ExprNode::Unary { op, expr } => {
            key.push('U');
            match op {
                UnaryOp::Not => key.push('!'),
                UnaryOp::IsNull => key.push('0'),
                UnaryOp::IsNotNull => key.push('1'),
            }
            key.push('(');
            fingerprint_expr(expr, key, params);
            key.push(')');
        }
        ExprNode::InList {
            expr,
            items,
            negated,
        } => {
            key.push_str(if *negated { "NI" } else { "IN" });
            key.push_str(&items.len().to_string());
            key.push('(');
            fingerprint_expr(expr, key, params);
            for item in items {
                key.push(',');
                fingerprint_expr(item, key, params);
            }
            key.push(')');
        }
        ExprNode::Between { expr, low, high } => {
            key.push_str("BW(");
            fingerprint_expr(expr, key, params);
            key.push(',');
            fingerprint_expr(low, key, params);
            key.push(',');
            fingerprint_expr(high, key, params);
            key.push(')');
        }
        ExprNode::LikeEscape {
            expr,
            pattern,
            escape,
            negated,
        } => {
            key.push_str(if *negated { "NL" } else { "LK" });
            key.push(*escape);
            key.push('(');
            fingerprint_expr(expr, key, params);
            key.push(',');
            fingerprint_expr(pattern, key, params);
            key.push(')');
        }
        ExprNode::ILike { expr, pattern } => {
            key.push_str("ILK(");
            fingerprint_expr(expr, key, params);
            key.push(',');
            fingerprint_expr(pattern, key, params);
            key.push(')');
        }
        ExprNode::Function {
            name,
            args,
            distinct,
        } => {
            key.push('F');
            key.push_str(name);
            if *distinct {
                key.push('D');
            }
            key.push('(');
            for (idx, a) in args.iter().enumerate() {
                if idx > 0 {
                    key.push(',');
                }
                fingerprint_expr(a, key, params);
            }
            key.push(')');
        }
        ExprNode::OrderBy { expr, dir } => {
            key.push_str(match dir {
                OrderDir::Asc => "OA(",
                OrderDir::Desc => "OD(",
            });
            fingerprint_expr(expr, key, params);
            key.push(')');
        }
        ExprNode::Alias { expr, alias } => {
            key.push_str("AL(");
            fingerprint_expr(expr, key, params);
            key.push(':');
            key.push_str(alias);
            key.push(')');
        }
        ExprNode::Case { whens, else_expr } => {
            key.push_str("CASE(");
            for (c, v) in whens {
                fingerprint_expr(c, key, params);
                key.push(':');
                fingerprint_expr(v, key, params);
                key.push(';');
            }
            if let Some(e) = else_expr {
                key.push_str("E:");
                fingerprint_expr(e, key, params);
            }
            key.push(')');
        }
        ExprNode::Cast { expr, sql_type } => {
            key.push_str("CAST(");
            fingerprint_expr(expr, key, params);
            key.push(':');
            key.push_str(sql_type);
            key.push(')');
        }
        ExprNode::Distinct(expr) => {
            key.push_str("DST(");
            fingerprint_expr(expr, key, params);
            key.push(')');
        }
        ExprNode::Subquery {
            sql: sub_sql,
            params: sub_params,
        } => {
            key.push_str("SQ{");
            key.push_str(sub_sql);
            key.push('}');
            params.extend(sub_params.iter().cloned());
        }
        ExprNode::InSubquery {
            expr,
            sql: sub_sql,
            params: sub_params,
            negated,
        } => {
            key.push_str(if *negated { "NISQ(" } else { "ISQ(" });
            fingerprint_expr(expr, key, params);
            key.push('{');
            key.push_str(sub_sql);
            key.push_str("})");
            params.extend(sub_params.iter().cloned());
        }
        ExprNode::Exists {
            sql: sub_sql,
            params: sub_params,
        } => {
            key.push_str("EX{");
            key.push_str(sub_sql);
            key.push('}');
            params.extend(sub_params.iter().cloned());
        }
        ExprNode::Window {
            func,
            partition_by,
            order_by,
        } => {
            key.push_str("WIN(");
            fingerprint_expr(func, key, params);
            key.push_str("|P:");
            for p in partition_by {
                fingerprint_expr(p, key, params);
            }
            key.push_str("|O:");
            for o in order_by {
                fingerprint_expr(o, key, params);
            }
            key.push(')');
        }
        ExprNode::Raw(r) => {
            key.push_str("R{");
            key.push_str(r);
            key.push('}');
        }
    }
}

fn fingerprint_select_core(
    stmt: &Select,
    key: &mut String,
    params: &mut Vec<SqlValue>,
    include_tail: bool,
) {
    key.push_str(if stmt.distinct { "SD|" } else { "S|" });
    for c in &stmt.columns {
        fingerprint_expr(c, key, params);
    }
    key.push_str("|F:");
    for tr in &stmt.from_tables {
        key.push_str(tr.table.name());
        if let Some(a) = &tr.alias {
            key.push('@');
            key.push_str(a);
        }
        key.push(',');
    }
    for cte_n in &stmt.from_ctes {
        key.push_str("CTE:");
        key.push_str(cte_n);
        key.push(',');
    }
    key.push_str("|J:");
    for j in &stmt.joins {
        key.push_str(if j.is_outer { "L:" } else { "I:" });
        match &j.target {
            JoinTarget::Table(tr) => {
                key.push_str(tr.table.name());
                if let Some(a) = &tr.alias {
                    key.push('@');
                    key.push_str(a);
                }
            }
            JoinTarget::Cte(c) => {
                key.push_str("CTE:");
                key.push_str(&c.name);
            }
        }
        key.push('(');
        fingerprint_expr(&j.on_clause, key, params);
        key.push(')');
    }
    key.push_str("|W:");
    for w in &stmt.where_clauses {
        fingerprint_expr(w, key, params);
    }
    key.push_str("|G:");
    for g in &stmt.group_by {
        fingerprint_expr(g, key, params);
    }
    key.push_str("|H:");
    for h in &stmt.having {
        fingerprint_expr(h, key, params);
    }
    if include_tail {
        key.push_str("|O:");
        for o in &stmt.order_by {
            fingerprint_expr(o, key, params);
        }
        if let Some(limit) = stmt.limit {
            key.push_str("|L");
            params.push(SqlValue::Integer(limit));
        }
        if let Some(offset) = stmt.offset {
            key.push_str("|OF");
            params.push(SqlValue::Integer(offset));
        }
    }
}

fn fingerprint_select(stmt: &Select, key: &mut String, params: &mut Vec<SqlValue>) {
    if !stmt.ctes.is_empty() {
        key.push_str("WITH|");
        for cte in &stmt.ctes {
            key.push_str(&cte.name);
            key.push('{');
            key.push_str(&cte.sql);
            key.push_str("}|");
            params.extend(cte.params.iter().cloned());
        }
    }
    if stmt.unions.is_empty() {
        fingerprint_select_core(stmt, key, params, true);
    } else {
        fingerprint_select_core(stmt, key, params, false);
        for (is_all, other) in &stmt.unions {
            key.push_str(if *is_all { "|UA|" } else { "|U|" });
            fingerprint_select_core(other, key, params, true);
        }
        key.push_str("|O:");
        for o in &stmt.order_by {
            fingerprint_expr(o, key, params);
        }
        if let Some(limit) = stmt.limit {
            key.push_str("|L");
            params.push(SqlValue::Integer(limit));
        }
        if let Some(offset) = stmt.offset {
            key.push_str("|OF");
            params.push(SqlValue::Integer(offset));
        }
    }
}

fn fingerprint_insert(stmt: &Insert, key: &mut String, params: &mut Vec<SqlValue>) {
    key.push_str("INS|");
    key.push_str(stmt.table.name());
    key.push('|');
    if let Some(pairs) = &stmt.values {
        for (col, val) in pairs {
            key.push_str(col);
            key.push('=');
            fingerprint_expr(val, key, params);
            key.push(',');
        }
    }
    if let Some(oc) = &stmt.on_conflict {
        key.push_str("|OC:");
        for el in &oc.index_elements {
            key.push_str(el);
            key.push(',');
        }
        match &oc.action {
            OnConflictAction::DoNothing => key.push_str("DN"),
            OnConflictAction::DoUpdate {
                set_clauses,
                where_clauses,
            } => {
                key.push_str("DU:");
                for (c, v) in set_clauses {
                    key.push_str(c);
                    key.push('=');
                    fingerprint_expr(v, key, params);
                    key.push(',');
                }
                for w in where_clauses {
                    fingerprint_expr(w, key, params);
                }
            }
        }
    }
    key.push_str("|R:");
    for r in &stmt.returning {
        fingerprint_expr(r, key, params);
    }
}

fn fingerprint_update(stmt: &Update, key: &mut String, params: &mut Vec<SqlValue>) {
    key.push_str("UPD|");
    key.push_str(stmt.table.name());
    key.push('|');
    for (col, val) in &stmt.values {
        key.push_str(col);
        key.push('=');
        fingerprint_expr(val, key, params);
        key.push(',');
    }
    key.push_str("|W:");
    for w in &stmt.where_clauses {
        fingerprint_expr(w, key, params);
    }
    key.push_str("|R:");
    for r in &stmt.returning {
        fingerprint_expr(r, key, params);
    }
}

fn fingerprint_delete(stmt: &Delete, key: &mut String, params: &mut Vec<SqlValue>) {
    key.push_str("DEL|");
    key.push_str(stmt.table.name());
    key.push_str("|W:");
    for w in &stmt.where_clauses {
        fingerprint_expr(w, key, params);
    }
    key.push_str("|R:");
    for r in &stmt.returning {
        fingerprint_expr(r, key, params);
    }
}

#[cfg(test)]
mod tests {
    use std::sync::Arc;

    use parking_lot::RwLock;

    use super::*;
    use crate::schema::{Column, ColumnDef, DataType, Table, TableDef, TableRef};
    use crate::sql::ColumnRef;

    fn sample_users_table() -> Table {
        let id = Column {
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
                table_name: Some("users".into()),
                table_def: None,
                alias_of: None,
                cte_meta: None,
            })),
        };
        let name = Column {
            def: Arc::new(RwLock::new(ColumnDef {
                name: "name".into(),
                data_type: DataType::String(Some(50)),
                primary_key: false,
                autoincrement: false,
                nullable: false,
                unique: false,
                index: true,
                default: None,
                server_default: None,
                foreign_key: None,
                table_name: Some("users".into()),
                table_def: None,
                alias_of: None,
                cte_meta: None,
            })),
        };
        Table {
            inner: Arc::new(TableDef {
                name: "users".into(),
                columns: vec![id, name],
                indexes: vec![],
            }),
        }
    }

    #[test]
    fn compiler_cache_reuses_sql_and_extracts_new_params() {
        let table = sample_users_table();
        let cache = SqlCompileCache::default();

        let make_select = |name: &str| Select {
            columns: vec![
                ExprNode::Column(ColumnRef {
                    table: Some("users".into()),
                    column: "id".into(),
                }),
                ExprNode::Column(ColumnRef {
                    table: Some("users".into()),
                    column: "name".into(),
                }),
            ],
            from_tables: vec![TableRef {
                table: table.clone(),
                alias: None,
            }],
            referenced_tables: vec![],
            from_ctes: vec![],
            ctes: vec![],
            joins: vec![],
            where_clauses: vec![ExprNode::Binary {
                left: Box::new(ExprNode::Column(ColumnRef {
                    table: Some("users".into()),
                    column: "name".into(),
                })),
                op: BinaryOp::Eq,
                right: Box::new(ExprNode::Literal(SqlValue::Text(name.into()))),
            }],
            group_by: vec![],
            having: vec![],
            order_by: vec![],
            limit: Some(10),
            offset: None,
            distinct: false,
            unions: vec![],
            includes: vec![],
            orm_model: None,
        };

        let first = compile_select_cached(&make_select("Alice"), Some(&cache)).unwrap();
        let second = compile_select_cached(&make_select("Bob"), Some(&cache)).unwrap();

        assert_eq!(first.sql, second.sql);
        assert_eq!(
            first.params,
            vec![SqlValue::Text("Alice".into()), SqlValue::Integer(10)]
        );
        assert_eq!(
            second.params,
            vec![SqlValue::Text("Bob".into()), SqlValue::Integer(10)]
        );
        let (hits, misses, entries) = cache.stats();
        assert_eq!((hits, misses, entries), (1, 1, 1));
    }

    #[test]
    fn handles_empty_in_list_safely() {
        let table = sample_users_table();
        let stmt = Select {
            columns: vec![ExprNode::Column(ColumnRef {
                table: Some("users".into()),
                column: "id".into(),
            })],
            from_tables: vec![TableRef { table, alias: None }],
            referenced_tables: vec![],
            from_ctes: vec![],
            ctes: vec![],
            joins: vec![],
            where_clauses: vec![ExprNode::InList {
                expr: Box::new(ExprNode::Column(ColumnRef {
                    table: Some("users".into()),
                    column: "id".into(),
                })),
                items: vec![],
                negated: false,
            }],
            group_by: vec![],
            having: vec![],
            order_by: vec![],
            limit: None,
            offset: None,
            distinct: false,
            unions: vec![],
            includes: vec![],
            orm_model: None,
        };
        let compiled = compile_select_cached(&stmt, None).unwrap();
        assert!(compiled.sql.contains("WHERE 1 != 1"));
    }

    #[test]
    fn compiles_cte_window_alias_and_on_conflict() {
        let table = sample_users_table();
        let cte = Arc::new(crate::schema::CteMeta {
            name: "ranked_users".into(),
            sql: "SELECT id, name FROM \"users\" WHERE name = ?".into(),
            params: vec![SqlValue::Text("Alice".into())],
            ast: None,
        });

        let win_expr = ExprNode::Window {
            func: Box::new(ExprNode::Function {
                name: "ROW_NUMBER".into(),
                args: vec![],
                distinct: false,
            }),
            partition_by: vec![ExprNode::Column(ColumnRef {
                table: Some("ranked_users".into()),
                column: "name".into(),
            })],
            order_by: vec![ExprNode::OrderBy {
                expr: Box::new(ExprNode::Column(ColumnRef {
                    table: Some("ranked_users".into()),
                    column: "id".into(),
                })),
                dir: crate::sql::OrderDir::Desc,
            }],
        };

        let stmt = Select {
            columns: vec![
                ExprNode::Column(ColumnRef {
                    table: Some("ranked_users".into()),
                    column: "id".into(),
                }),
                ExprNode::Alias {
                    expr: Box::new(win_expr),
                    alias: "rn".into(),
                },
            ],
            from_tables: vec![],
            referenced_tables: vec![],
            from_ctes: vec!["ranked_users".into()],
            ctes: vec![cte],
            joins: vec![],
            where_clauses: vec![],
            group_by: vec![],
            having: vec![],
            order_by: vec![],
            limit: None,
            offset: None,
            distinct: false,
            unions: vec![],
            includes: vec![],
            orm_model: None,
        };
        let compiled = compile_select_cached(&stmt, None).unwrap();
        assert_eq!(
            compiled.sql,
            "WITH \"ranked_users\" AS (SELECT id, name FROM \"users\" WHERE name = ?) \
             SELECT \"ranked_users\".\"id\", ROW_NUMBER() OVER (PARTITION BY \"ranked_users\".\"name\" ORDER BY \"ranked_users\".\"id\" DESC) AS \"rn\" \
             FROM \"ranked_users\""
        );
        assert_eq!(compiled.params, vec![SqlValue::Text("Alice".into())]);

        let ins = crate::sql::stmt::Insert {
            table,
            values: Some(vec![
                ("id".into(), ExprNode::Literal(SqlValue::Integer(1))),
                (
                    "name".into(),
                    ExprNode::Literal(SqlValue::Text("Bob".into())),
                ),
            ]),
            returning: vec![],
            on_conflict: Some(crate::sql::stmt::OnConflictSpec {
                index_elements: vec!["id".into()],
                action: crate::sql::stmt::OnConflictAction::DoUpdate {
                    set_clauses: vec![(
                        "name".into(),
                        ExprNode::Column(ColumnRef {
                            table: Some("excluded".into()),
                            column: "name".into(),
                        }),
                    )],
                    where_clauses: vec![],
                },
            }),
        };
        let compiled_ins = compile_insert_cached(&ins, None).unwrap();
        assert_eq!(
            compiled_ins.sql,
            "INSERT INTO \"users\" (\"id\", \"name\") VALUES (?, ?) ON CONFLICT (\"id\") DO UPDATE SET \"name\" = \"excluded\".\"name\""
        );
        assert_eq!(
            compiled_ins.params,
            vec![SqlValue::Integer(1), SqlValue::Text("Bob".into())]
        );
    }

    #[test]
    fn compiles_postgres_and_mysql_dialects_and_isolates_cache() {
        let table = sample_users_table();
        let cache = SqlCompileCache::default();
        let pg = crate::dialect::get_dialect(Some("postgresql")).unwrap();
        let my = crate::dialect::get_dialect(Some("mysql")).unwrap();

        let sel = Select {
            columns: vec![ExprNode::Binary {
                left: Box::new(ExprNode::Column(ColumnRef {
                    table: Some("users".into()),
                    column: "name".into(),
                })),
                op: BinaryOp::Concat,
                right: Box::new(ExprNode::Literal(SqlValue::Text("!".into()))),
            }],
            from_tables: vec![TableRef {
                table: table.clone(),
                alias: None,
            }],
            referenced_tables: vec![],
            from_ctes: vec![],
            ctes: vec![],
            joins: vec![],
            where_clauses: vec![ExprNode::ILike {
                expr: Box::new(ExprNode::Column(ColumnRef {
                    table: Some("users".into()),
                    column: "name".into(),
                })),
                pattern: Box::new(ExprNode::Literal(SqlValue::Text("a%".into()))),
            }],
            group_by: vec![],
            having: vec![],
            order_by: vec![],
            limit: None,
            offset: Some(5),
            distinct: false,
            unions: vec![],
            includes: vec![],
            orm_model: None,
        };

        let pg_sql = compile_select_cached_for(&sel, Some(&cache), pg).unwrap();
        assert_eq!(
            pg_sql.sql,
            "SELECT \"users\".\"name\" || $1 FROM \"users\" WHERE \"users\".\"name\" ILIKE $2 OFFSET $3"
        );
        assert_eq!(pg_sql.params.len(), 3);

        let my_sql = compile_select_cached_for(&sel, Some(&cache), my).unwrap();
        assert_eq!(
            my_sql.sql,
            "SELECT CONCAT(`users`.`name`, ?) FROM `users` WHERE LOWER(`users`.`name`) LIKE LOWER(?) LIMIT 18446744073709551615 OFFSET ?"
        );
        assert_eq!(cache.stats().2, 2);

        let ins = crate::sql::stmt::Insert {
            table,
            values: Some(vec![
                ("id".into(), ExprNode::Literal(SqlValue::Integer(1))),
                (
                    "name".into(),
                    ExprNode::Literal(SqlValue::Text("Bob".into())),
                ),
            ]),
            returning: vec![ExprNode::Column(ColumnRef {
                table: Some("users".into()),
                column: "id".into(),
            })],
            on_conflict: Some(crate::sql::stmt::OnConflictSpec {
                index_elements: vec!["id".into()],
                action: crate::sql::stmt::OnConflictAction::DoUpdate {
                    set_clauses: vec![(
                        "name".into(),
                        ExprNode::Column(ColumnRef {
                            table: Some("excluded".into()),
                            column: "name".into(),
                        }),
                    )],
                    where_clauses: vec![],
                },
            }),
        };
        let pg_ins = compile_insert_cached_for(&ins, None, pg).unwrap();
        assert_eq!(
            pg_ins.sql,
            "INSERT INTO \"users\" (\"id\", \"name\") VALUES ($1, $2) ON CONFLICT (\"id\") DO UPDATE SET \"name\" = EXCLUDED.\"name\" RETURNING \"users\".\"id\""
        );
        let my_ins = compile_insert_cached_for(&ins, None, my).unwrap();
        assert_eq!(
            my_ins.sql,
            "INSERT INTO `users` (`id`, `name`) VALUES (?, ?) ON DUPLICATE KEY UPDATE `name` = VALUES(`name`)"
        );
    }
}
