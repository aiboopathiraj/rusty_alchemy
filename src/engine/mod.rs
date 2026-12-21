pub mod pool;
pub mod url;

use std::sync::Arc;

use parking_lot::Mutex;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList, PyTuple};
use rusqlite::types::ToSql;

use crate::engine::pool::{ConnectionPool, PoolConfig, PooledConnection};
use crate::engine::url::DatabaseUrl;
use crate::error::{Result, RustyAlchemyError};
use crate::result::QueryResult;
use crate::sql::cache::SqlCompileCache;
use crate::sql::compiler::{
    compile_delete_cached, compile_insert_batch_sql, compile_insert_cached, compile_select_cached,
    compile_update_cached,
};
use crate::sql::stmt::{Delete, Insert, Select, Update};
use crate::sql::ExprNode;
use crate::value::{BoundParams, SqlValue};

#[pyclass(name = "Engine", module = "rusty_alchemy._core")]
pub struct Engine {
    url: DatabaseUrl,
    pool: ConnectionPool,
    cache: SqlCompileCache,
    echo: bool,
}

#[pymethods]
impl Engine {
    #[new]
    #[pyo3(signature = (url, *, echo=false, pool_size=5, max_overflow=10, foreign_keys=true, wal_mode=true))]
    pub fn new(
        url: &str,
        echo: bool,
        pool_size: usize,
        max_overflow: usize,
        foreign_keys: bool,
        wal_mode: bool,
    ) -> PyResult<Self> {
        let parsed = DatabaseUrl::parse(url)?;
        let config = PoolConfig {
            pool_size,
            max_overflow,
            foreign_keys,
            wal_mode,
            ..Default::default()
        };
        let pool = ConnectionPool::new(&parsed.target, config)?;
        Ok(Self {
            url: parsed,
            pool,
            cache: SqlCompileCache::default(),
            echo,
        })
    }

    #[getter]
    pub fn url(&self) -> &str {
        &self.url.raw
    }

    #[getter]
    pub fn dialect_name(&self) -> &str {
        &self.url.dialect
    }

    #[getter]
    pub fn echo(&self) -> bool {
        self.echo
    }

    #[setter]
    pub fn set_echo(&mut self, value: bool) {
        self.echo = value;
    }

    pub fn pool_status(&self) -> (usize, usize) {
        self.pool.pool_status()
    }

    pub fn compile_cache_stats(&self) -> (u64, u64, usize) {
        self.cache.stats()
    }

    pub fn clear_compile_cache(&self) {
        self.cache.clear();
    }

    pub fn connect(&self, py: Python<'_>) -> PyResult<Connection> {
        let pool = self.pool.clone();
        let pooled = py.detach(|| pool.checkout())?;
        Ok(Connection {
            inner: Arc::new(Mutex::new(Some(pooled))),
            cache: self.cache.clone(),
            echo: self.echo,
            in_tx: false,
            savepoint_depth: 0,
            auto_tx_context: false,
        })
    }

    pub fn begin(&self, py: Python<'_>) -> PyResult<Connection> {
        let mut conn = self.connect(py)?;
        conn.begin(py)?;
        conn.auto_tx_context = true;
        Ok(conn)
    }

    #[pyo3(signature = (target, params=None))]
    pub fn execute(
        &self,
        py: Python<'_>,
        target: &Bound<'_, PyAny>,
        params: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<QueryResult> {
        let mut conn = self.connect(py)?;
        let is_write = is_write_target(target);
        if is_write {
            conn.begin(py)?;
            match conn.execute(py, target, params) {
                Ok(res) => {
                    conn.commit(py)?;
                    conn.close();
                    Ok(res)
                }
                Err(e) => {
                    let _ = conn.rollback(py);
                    conn.close();
                    Err(e)
                }
            }
        } else {
            let res = conn.execute(py, target, params);
            conn.close();
            res
        }
    }

    #[pyo3(signature = (sql, rows))]
    pub fn executemany(&self, py: Python<'_>, sql: &str, rows: &Bound<'_, PyAny>) -> PyResult<i64> {
        let mut conn = self.connect(py)?;
        conn.begin(py)?;
        match conn.executemany(py, sql, rows) {
            Ok(affected) => {
                conn.commit(py)?;
                conn.close();
                Ok(affected)
            }
            Err(e) => {
                let _ = conn.rollback(py);
                conn.close();
                Err(e)
            }
        }
    }

    pub fn dispose(&self) {
        self.pool.dispose();
    }

    pub fn __repr__(&self) -> String {
        format!("Engine({})", self.url.raw)
    }
}

fn is_write_target(target: &Bound<'_, PyAny>) -> bool {
    target.is_instance_of::<Insert>()
        || target.is_instance_of::<Update>()
        || target.is_instance_of::<Delete>()
}

#[pyclass(name = "Connection", module = "rusty_alchemy._core")]
pub struct Connection {
    inner: Arc<Mutex<Option<PooledConnection>>>,
    cache: SqlCompileCache,
    echo: bool,
    in_tx: bool,
    savepoint_depth: usize,
    auto_tx_context: bool,
}

impl Connection {
    pub fn execute_sql_str(&self, py: Python<'_>, sql: &str) -> PyResult<QueryResult> {
        let bound = BoundParams::default();
        self.log_sql(sql, &bound);
        let inner = self.inner.clone();
        let sql_owned = sql.to_string();
        let result = py.detach(|| execute_raw_sql(&inner, &sql_owned, &bound))?;
        Ok(result)
    }

    fn log_sql(&self, sql: &str, params: &BoundParams) {
        if self.echo {
            eprintln!("[rusty_alchemy SQL] {sql} | params={params:?}");
        }
    }

    fn execute_insert_batch(
        &self,
        py: Python<'_>,
        ins: &Insert,
        rows_obj: &Bound<'_, PyAny>,
    ) -> PyResult<QueryResult> {
        let mut dicts: Vec<Bound<'_, PyDict>> = Vec::new();
        if let Ok(list) = rows_obj.cast::<PyList>() {
            dicts.reserve(list.len());
            for item in list.iter() {
                dicts.push(item.cast::<PyDict>()?.clone());
            }
        } else {
            for item in rows_obj.try_iter()? {
                let item = item?;
                dicts.push(item.cast::<PyDict>()?.clone());
            }
        }

        if dicts.is_empty() {
            return Ok(QueryResult::empty(0, None));
        }

        let mut col_names: Vec<String> = Vec::with_capacity(dicts[0].len());
        for (k, _) in dicts[0].iter() {
            col_names.push(k.extract::<String>()?);
        }

        let mut batch_values: Vec<Vec<SqlValue>> = Vec::with_capacity(dicts.len());
        for dict in &dicts {
            let mut row = Vec::with_capacity(col_names.len());
            for col in &col_names {
                match dict.get_item(col)? {
                    Some(v) => row.push(SqlValue::from_py(&v)?),
                    None => row.push(SqlValue::Null),
                }
            }
            batch_values.push(row);
        }

        let (sql, tail_params) = compile_insert_batch_sql(
            &ins.table,
            &col_names,
            &ins.returning,
            ins.on_conflict.as_ref(),
        );
        if !tail_params.is_empty() {
            for row in &mut batch_values {
                row.extend(tail_params.iter().cloned());
            }
        }
        if self.echo {
            eprintln!(
                "[rusty_alchemy SQL] BATCH ({} rows) | {sql}",
                batch_values.len()
            );
        }

        let inner = self.inner.clone();
        let has_returning = !ins.returning.is_empty();
        let result =
            py.detach(|| execute_insert_batch_raw(&inner, &sql, &batch_values, has_returning))?;
        Ok(result)
    }
}

#[pymethods]
impl Connection {
    #[getter]
    pub fn closed(&self) -> bool {
        self.inner.lock().is_none()
    }

    #[getter]
    pub fn in_transaction(&self) -> bool {
        self.in_tx
    }

    pub fn begin(&mut self, py: Python<'_>) -> PyResult<()> {
        if self.in_tx {
            return Err(RustyAlchemyError::Programming(
                "Connection already has an active transaction; use begin_nested() for a savepoint"
                    .to_string(),
            )
            .into());
        }
        let inner = self.inner.clone();
        if self.echo {
            eprintln!("[rusty_alchemy SQL] BEGIN");
        }
        py.detach(|| -> Result<()> {
            let mut guard = inner.lock();
            let pooled = guard.as_mut().ok_or_else(|| {
                RustyAlchemyError::Operational("Connection is closed".to_string())
            })?;
            pooled.as_conn().execute_batch("BEGIN")?;
            Ok(())
        })?;
        self.in_tx = true;
        Ok(())
    }

    pub fn begin_nested(&mut self, py: Python<'_>) -> PyResult<String> {
        if !self.in_tx {
            self.begin(py)?;
        }
        self.savepoint_depth += 1;
        let sp_name = format!("ra_sp_{}", self.savepoint_depth);
        let sql = format!("SAVEPOINT {sp_name}");
        if self.echo {
            eprintln!("[rusty_alchemy SQL] {sql}");
        }
        let inner = self.inner.clone();
        py.detach(|| -> Result<()> {
            let mut guard = inner.lock();
            let pooled = guard.as_mut().ok_or_else(|| {
                RustyAlchemyError::Operational("Connection is closed".to_string())
            })?;
            pooled.as_conn().execute_batch(&sql)?;
            Ok(())
        })?;
        Ok(sp_name)
    }

    pub fn release_savepoint(&mut self, py: Python<'_>, name: &str) -> PyResult<()> {
        let sql = format!("RELEASE SAVEPOINT {name}");
        if self.echo {
            eprintln!("[rusty_alchemy SQL] {sql}");
        }
        let inner = self.inner.clone();
        py.detach(|| -> Result<()> {
            let mut guard = inner.lock();
            let pooled = guard.as_mut().ok_or_else(|| {
                RustyAlchemyError::Operational("Connection is closed".to_string())
            })?;
            pooled.as_conn().execute_batch(&sql)?;
            Ok(())
        })?;
        self.savepoint_depth = self.savepoint_depth.saturating_sub(1);
        Ok(())
    }

    pub fn rollback_savepoint(&mut self, py: Python<'_>, name: &str) -> PyResult<()> {
        let sql = format!("ROLLBACK TO SAVEPOINT {name}; RELEASE SAVEPOINT {name}");
        if self.echo {
            eprintln!("[rusty_alchemy SQL] {sql}");
        }
        let inner = self.inner.clone();
        py.detach(|| -> Result<()> {
            let mut guard = inner.lock();
            let pooled = guard.as_mut().ok_or_else(|| {
                RustyAlchemyError::Operational("Connection is closed".to_string())
            })?;
            pooled.as_conn().execute_batch(&sql)?;
            Ok(())
        })?;
        self.savepoint_depth = self.savepoint_depth.saturating_sub(1);
        Ok(())
    }

    pub fn commit(&mut self, py: Python<'_>) -> PyResult<()> {
        if !self.in_tx {
            return Ok(());
        }
        if self.echo {
            eprintln!("[rusty_alchemy SQL] COMMIT");
        }
        let inner = self.inner.clone();
        py.detach(|| -> Result<()> {
            let mut guard = inner.lock();
            let pooled = guard.as_mut().ok_or_else(|| {
                RustyAlchemyError::Operational("Connection is closed".to_string())
            })?;
            pooled.as_conn().execute_batch("COMMIT")?;
            Ok(())
        })?;
        self.in_tx = false;
        self.savepoint_depth = 0;
        Ok(())
    }

    pub fn rollback(&mut self, py: Python<'_>) -> PyResult<()> {
        if !self.in_tx {
            return Ok(());
        }
        if self.echo {
            eprintln!("[rusty_alchemy SQL] ROLLBACK");
        }
        let inner = self.inner.clone();
        py.detach(|| -> Result<()> {
            let mut guard = inner.lock();
            let pooled = guard.as_mut().ok_or_else(|| {
                RustyAlchemyError::Operational("Connection is closed".to_string())
            })?;
            if !pooled.as_conn().is_autocommit() {
                pooled.as_conn().execute_batch("ROLLBACK")?;
            }
            Ok(())
        })?;
        self.in_tx = false;
        self.savepoint_depth = 0;
        Ok(())
    }

    #[pyo3(signature = (target, params=None))]
    pub fn execute(
        &self,
        py: Python<'_>,
        target: &Bound<'_, PyAny>,
        params: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<QueryResult> {
        // 1. Raw SQL string
        if let Ok(sql) = target.extract::<&str>() {
            let bound = BoundParams::from_py(params)?;
            self.log_sql(sql, &bound);
            let inner = self.inner.clone();
            let sql_owned = sql.to_string();
            let result = py.detach(|| execute_raw_sql(&inner, &sql_owned, &bound))?;
            return Ok(result);
        }

        // 2. Compiled SQL statement builders
        if let Ok(sel) = target.extract::<PyRef<'_, Select>>() {
            let compiled = compile_select_cached(&sel, Some(&self.cache))?;
            let bound = BoundParams::Positional(compiled.params);
            self.log_sql(&compiled.sql, &bound);
            let inner = self.inner.clone();
            let result = py.detach(|| execute_raw_sql(&inner, &compiled.sql, &bound))?;
            return Ok(result);
        }

        if let Ok(ins) = target.extract::<PyRef<'_, Insert>>() {
            if ins.values.is_none() {
                if let Some(rows_obj) = params {
                    return self.execute_insert_batch(py, &ins, rows_obj);
                }
            }
            let compiled = compile_insert_cached(&ins, Some(&self.cache))?;
            let bound = BoundParams::Positional(compiled.params);
            self.log_sql(&compiled.sql, &bound);
            let inner = self.inner.clone();
            let result = py.detach(|| execute_raw_sql(&inner, &compiled.sql, &bound))?;
            return Ok(result);
        }

        if let Ok(upd) = target.extract::<PyRef<'_, Update>>() {
            let compiled = compile_update_cached(&upd, Some(&self.cache))?;
            let bound = BoundParams::Positional(compiled.params);
            self.log_sql(&compiled.sql, &bound);
            let inner = self.inner.clone();
            let result = py.detach(|| execute_raw_sql(&inner, &compiled.sql, &bound))?;
            return Ok(result);
        }

        if let Ok(del) = target.extract::<PyRef<'_, Delete>>() {
            let compiled = compile_delete_cached(&del, Some(&self.cache))?;
            let bound = BoundParams::Positional(compiled.params);
            self.log_sql(&compiled.sql, &bound);
            let inner = self.inner.clone();
            let result = py.detach(|| execute_raw_sql(&inner, &compiled.sql, &bound))?;
            return Ok(result);
        }

        // 3. Support TextClause (ExprNode::Raw) if passed directly
        if let Ok(expr) = target.extract::<PyRef<'_, crate::sql::Expr>>() {
            if let ExprNode::Raw(raw_sql) = &expr.node {
                let bound = BoundParams::from_py(params)?;
                self.log_sql(raw_sql, &bound);
                let inner = self.inner.clone();
                let sql_owned = raw_sql.clone();
                let result = py.detach(|| execute_raw_sql(&inner, &sql_owned, &bound))?;
                return Ok(result);
            }
        }

        Err(RustyAlchemyError::Argument(format!(
            "execute() expected SQL string or Select/Insert/Update/Delete statement, got {}",
            target.repr()?
        ))
        .into())
    }

    #[pyo3(signature = (sql, rows))]
    pub fn executemany(&self, py: Python<'_>, sql: &str, rows: &Bound<'_, PyAny>) -> PyResult<i64> {
        let mut parsed_rows = Vec::new();
        if let Ok(list) = rows.cast::<PyList>() {
            parsed_rows.reserve(list.len());
            for item in list.iter() {
                parsed_rows.push(BoundParams::from_py(Some(&item))?);
            }
        } else if let Ok(tuple) = rows.cast::<PyTuple>() {
            parsed_rows.reserve(tuple.len());
            for item in tuple.iter() {
                parsed_rows.push(BoundParams::from_py(Some(&item))?);
            }
        } else {
            for item in rows.try_iter()? {
                let item = item?;
                parsed_rows.push(BoundParams::from_py(Some(&item))?);
            }
        }

        if self.echo {
            eprintln!(
                "[rusty_alchemy SQL] EXECUTEMANY ({} rows) | {sql}",
                parsed_rows.len()
            );
        }

        let inner = self.inner.clone();
        let sql_owned = sql.to_string();
        let affected = py.detach(|| execute_many_raw(&inner, &sql_owned, &parsed_rows))?;
        Ok(affected)
    }

    pub fn close(&self) {
        let mut guard = self.inner.lock();
        if let Some(mut pooled) = guard.take() {
            pooled.release();
        }
    }

    pub fn __enter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }

    #[pyo3(signature = (exc_type=None, _exc_val=None, _exc_tb=None))]
    pub fn __exit__(
        &mut self,
        py: Python<'_>,
        exc_type: Option<&Bound<'_, PyAny>>,
        _exc_val: Option<&Bound<'_, PyAny>>,
        _exc_tb: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<bool> {
        if self.auto_tx_context && self.in_tx {
            if exc_type.is_some() {
                let _ = self.rollback(py);
            } else {
                let res = self.commit(py);
                self.close();
                res?;
                return Ok(false);
            }
        } else if self.in_tx && exc_type.is_some() {
            let _ = self.rollback(py);
        }
        self.close();
        Ok(false)
    }
}

pub fn execute_raw_sql(
    inner: &Arc<Mutex<Option<PooledConnection>>>,
    sql: &str,
    params: &BoundParams,
) -> Result<QueryResult> {
    let mut guard = inner.lock();
    let pooled = guard
        .as_mut()
        .ok_or_else(|| RustyAlchemyError::Operational("Connection is closed".to_string()))?;
    let conn = pooled.as_conn();

    let is_empty_params = match params {
        BoundParams::Positional(v) => v.is_empty(),
        BoundParams::Named(v) => v.is_empty(),
    };
    if is_empty_params && sql.trim_end().trim_end_matches(';').contains(';') {
        conn.execute_batch(sql)?;
        return Ok(QueryResult::empty(0, None));
    }

    let mut stmt = conn.prepare(sql)?;
    let col_count = stmt.column_count();

    if col_count == 0 {
        let affected = match params {
            BoundParams::Positional(vals) => {
                let refs: Vec<&dyn ToSql> = vals.iter().map(|v| v as &dyn ToSql).collect();
                stmt.execute(refs.as_slice())?
            }
            BoundParams::Named(pairs) => {
                let named_keys: Vec<String> = pairs
                    .iter()
                    .map(|(k, _)| {
                        if k.starts_with(':') || k.starts_with('@') || k.starts_with('$') {
                            k.clone()
                        } else {
                            format!(":{k}")
                        }
                    })
                    .collect();
                let refs: Vec<(&str, &dyn ToSql)> = named_keys
                    .iter()
                    .zip(pairs.iter())
                    .map(|(k, (_, v))| (k.as_str(), v as &dyn ToSql))
                    .collect();
                stmt.execute(refs.as_slice())?
            }
        };
        let last_id = conn.last_insert_rowid();
        let lastrowid = if last_id > 0 { Some(last_id) } else { None };
        return Ok(QueryResult::empty(affected as i64, lastrowid));
    }

    let columns: Vec<String> = stmt
        .column_names()
        .iter()
        .map(|s| (*s).to_string())
        .collect();

    let mut rows_vec = Vec::new();
    let collect_row = |row: &rusqlite::Row<'_>| -> rusqlite::Result<Vec<SqlValue>> {
        let mut vals = Vec::with_capacity(col_count);
        for i in 0..col_count {
            vals.push(SqlValue::from_sqlite_ref(row.get_ref(i)?));
        }
        Ok(vals)
    };

    match params {
        BoundParams::Positional(vals) => {
            let refs: Vec<&dyn ToSql> = vals.iter().map(|v| v as &dyn ToSql).collect();
            let mut rows_iter = stmt.query(refs.as_slice())?;
            while let Some(row) = rows_iter.next()? {
                rows_vec.push(collect_row(row)?);
            }
        }
        BoundParams::Named(pairs) => {
            let named_keys: Vec<String> = pairs
                .iter()
                .map(|(k, _)| {
                    if k.starts_with(':') || k.starts_with('@') || k.starts_with('$') {
                        k.clone()
                    } else {
                        format!(":{k}")
                    }
                })
                .collect();
            let refs: Vec<(&str, &dyn ToSql)> = named_keys
                .iter()
                .zip(pairs.iter())
                .map(|(k, (_, v))| (k.as_str(), v as &dyn ToSql))
                .collect();
            let mut rows_iter = stmt.query(refs.as_slice())?;
            while let Some(row) = rows_iter.next()? {
                rows_vec.push(collect_row(row)?);
            }
        }
    }

    let last_id = conn.last_insert_rowid();
    let lastrowid = if last_id > 0 { Some(last_id) } else { None };
    let affected = if sql.trim_start().to_ascii_uppercase().starts_with("SELECT") {
        rows_vec.len() as i64
    } else {
        conn.changes() as i64
    };
    Ok(QueryResult::with_rows(
        columns, rows_vec, affected, lastrowid,
    ))
}

pub fn execute_many_raw(
    inner: &Arc<Mutex<Option<PooledConnection>>>,
    sql: &str,
    rows: &[BoundParams],
) -> Result<i64> {
    if rows.is_empty() {
        return Ok(0);
    }
    let mut guard = inner.lock();
    let pooled = guard
        .as_mut()
        .ok_or_else(|| RustyAlchemyError::Operational("Connection is closed".to_string()))?;
    let conn = pooled.as_conn();
    let mut stmt = conn.prepare(sql)?;
    let mut total_affected: i64 = 0;

    for row_params in rows {
        let affected = match row_params {
            BoundParams::Positional(vals) => {
                let refs: Vec<&dyn ToSql> = vals.iter().map(|v| v as &dyn ToSql).collect();
                stmt.execute(refs.as_slice())?
            }
            BoundParams::Named(pairs) => {
                let named_keys: Vec<String> = pairs
                    .iter()
                    .map(|(k, _)| {
                        if k.starts_with(':') || k.starts_with('@') || k.starts_with('$') {
                            k.clone()
                        } else {
                            format!(":{k}")
                        }
                    })
                    .collect();
                let refs: Vec<(&str, &dyn ToSql)> = named_keys
                    .iter()
                    .zip(pairs.iter())
                    .map(|(k, (_, v))| (k.as_str(), v as &dyn ToSql))
                    .collect();
                stmt.execute(refs.as_slice())?
            }
        };
        total_affected += affected as i64;
    }

    Ok(total_affected)
}

pub fn execute_insert_batch_raw(
    inner: &Arc<Mutex<Option<PooledConnection>>>,
    sql: &str,
    rows: &[Vec<SqlValue>],
    has_returning: bool,
) -> Result<QueryResult> {
    let mut guard = inner.lock();
    let pooled = guard
        .as_mut()
        .ok_or_else(|| RustyAlchemyError::Operational("Connection is closed".to_string()))?;
    let conn = pooled.as_conn();
    let mut stmt = conn.prepare(sql)?;

    if !has_returning {
        let mut total_affected: i64 = 0;
        for row_vals in rows {
            let refs: Vec<&dyn ToSql> = row_vals.iter().map(|v| v as &dyn ToSql).collect();
            total_affected += stmt.execute(refs.as_slice())? as i64;
        }
        let last_id = conn.last_insert_rowid();
        let lastrowid = if last_id > 0 { Some(last_id) } else { None };
        return Ok(QueryResult::empty(total_affected, lastrowid));
    }

    let col_count = stmt.column_count();
    let columns: Vec<String> = stmt
        .column_names()
        .iter()
        .map(|s| (*s).to_string())
        .collect();
    let mut out_rows = Vec::with_capacity(rows.len());

    for row_vals in rows {
        let refs: Vec<&dyn ToSql> = row_vals.iter().map(|v| v as &dyn ToSql).collect();
        let mut q = stmt.query(refs.as_slice())?;
        while let Some(r) = q.next()? {
            let mut vals = Vec::with_capacity(col_count);
            for i in 0..col_count {
                vals.push(SqlValue::from_sqlite_ref(r.get_ref(i)?));
            }
            out_rows.push(vals);
        }
    }

    let last_id = conn.last_insert_rowid();
    let lastrowid = if last_id > 0 { Some(last_id) } else { None };
    let affected = out_rows.len() as i64;
    Ok(QueryResult::with_rows(
        columns, out_rows, affected, lastrowid,
    ))
}
