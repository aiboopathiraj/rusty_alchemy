pub mod pool;
pub mod url;

use std::sync::Arc;

use parking_lot::Mutex;
use pyo3::prelude::*;
use pyo3::types::{PyList, PyTuple};
use rusqlite::types::ToSql;

use crate::engine::pool::{ConnectionPool, PoolConfig, PooledConnection};
use crate::engine::url::DatabaseUrl;
use crate::error::{Result, RustyAlchemyError};
use crate::result::QueryResult;
use crate::value::{BoundParams, SqlValue};

#[pyclass(name = "Engine", module = "rusty_alchemy._core")]
pub struct Engine {
    url: DatabaseUrl,
    pool: ConnectionPool,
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

    pub fn connect(&self, py: Python<'_>) -> PyResult<Connection> {
        let pool = self.pool.clone();
        let pooled = py.detach(|| pool.checkout())?;
        Ok(Connection {
            inner: Arc::new(Mutex::new(Some(pooled))),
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

    #[pyo3(signature = (sql, params=None))]
    pub fn execute(
        &self,
        py: Python<'_>,
        sql: &str,
        params: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<QueryResult> {
        let conn = self.connect(py)?;
        let res = conn.execute(py, sql, params);
        conn.close();
        res
    }

    #[pyo3(signature = (sql, rows))]
    pub fn executemany(
        &self,
        py: Python<'_>,
        sql: &str,
        rows: &Bound<'_, PyAny>,
    ) -> PyResult<i64> {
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

#[pyclass(name = "Connection", module = "rusty_alchemy._core")]
pub struct Connection {
    inner: Arc<Mutex<Option<PooledConnection>>>,
    echo: bool,
    in_tx: bool,
    savepoint_depth: usize,
    auto_tx_context: bool,
}

impl Connection {
    fn log_sql(&self, sql: &str, params: &BoundParams) {
        if self.echo {
            eprintln!("[rusty_alchemy SQL] {sql} | params={params:?}");
        }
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
            return Err(RustyAlchemyError::InvalidOperation_msg(
                "Connection already has an active transaction; use begin_nested() for a savepoint",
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

    #[pyo3(signature = (sql, params=None))]
    pub fn execute(
        &self,
        py: Python<'_>,
        sql: &str,
        params: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<QueryResult> {
        let bound = BoundParams::from_py(params)?;
        self.log_sql(sql, &bound);
        let inner = self.inner.clone();
        let sql_owned = sql.to_string();

        let result = py.detach(|| execute_raw_sql(&inner, &sql_owned, &bound))?;
        Ok(result)
    }

    #[pyo3(signature = (sql, rows))]
    pub fn executemany(
        &self,
        py: Python<'_>,
        sql: &str,
        rows: &Bound<'_, PyAny>,
    ) -> PyResult<i64> {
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

impl RustyAlchemyError {
    #[allow(non_snake_case)]
    fn InvalidOperation_msg(msg: &str) -> Self {
        Self::Programming(msg.to_string())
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

    // Detect multi-statement DDL scripts when no params are passed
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

    let columns: Vec<String> = stmt.column_names().iter().map(|s| (*s).to_string()).collect();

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
    Ok(QueryResult::with_rows(columns, rows_vec, affected, lastrowid))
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
