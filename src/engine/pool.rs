use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use parking_lot::{Condvar, Mutex};
use rusqlite::{Connection as RusqliteConn, OpenFlags};

use crate::engine::url::SqliteTarget;
use crate::error::{Result, RustyAlchemyError};

#[derive(Clone, Debug)]
pub struct PoolConfig {
    pub pool_size: usize,
    pub max_overflow: usize,
    pub foreign_keys: bool,
    pub wal_mode: bool,
    pub busy_timeout_ms: u64,
    pub pool_timeout_secs: u64,
}

impl Default for PoolConfig {
    fn default() -> Self {
        Self {
            pool_size: 5,
            max_overflow: 10,
            foreign_keys: true,
            wal_mode: true,
            busy_timeout_ms: 5000,
            pool_timeout_secs: 30,
        }
    }
}

pub struct MemoryPoolInner {
    config: PoolConfig,
    state: Mutex<MemoryPoolState>,
    available: Condvar,
}

struct MemoryPoolState {
    conn: Option<RusqliteConn>,
    checked_out: bool,
    disposed: bool,
}

pub struct FilePoolInner {
    path: PathBuf,
    config: PoolConfig,
    state: Mutex<FilePoolState>,
    available: Condvar,
}

struct FilePoolState {
    idle: Vec<RusqliteConn>,
    checked_out: usize,
    disposed: bool,
}

#[derive(Clone)]
pub enum ConnectionPool {
    Memory(Arc<MemoryPoolInner>),
    File(Arc<FilePoolInner>),
}

impl ConnectionPool {
    pub fn new(target: &SqliteTarget, config: PoolConfig) -> Result<Self> {
        match target {
            SqliteTarget::Memory => {
                let conn = RusqliteConn::open_in_memory()?;
                configure_sqlite_connection(&conn, &config, false)?;
                Ok(Self::Memory(Arc::new(MemoryPoolInner {
                    config,
                    state: Mutex::new(MemoryPoolState {
                        conn: Some(conn),
                        checked_out: false,
                        disposed: false,
                    }),
                    available: Condvar::new(),
                })))
            }
            SqliteTarget::File(path) => {
                let initial = open_file_connection(path, &config)?;
                let mut idle = Vec::with_capacity(config.pool_size.max(1));
                idle.push(initial);
                Ok(Self::File(Arc::new(FilePoolInner {
                    path: path.clone(),
                    config,
                    state: Mutex::new(FilePoolState {
                        idle,
                        checked_out: 0,
                        disposed: false,
                    }),
                    available: Condvar::new(),
                })))
            }
        }
    }

    pub fn checkout(&self) -> Result<PooledConnection> {
        match self {
            Self::Memory(inner) => {
                let timeout = Duration::from_secs(inner.config.pool_timeout_secs);
                let deadline = std::time::Instant::now() + timeout;
                let mut state = inner.state.lock();
                loop {
                    if state.disposed {
                        return Err(RustyAlchemyError::Operational(
                            "Engine pool has been disposed".to_string(),
                        ));
                    }
                    if let Some(conn) = state.conn.take() {
                        state.checked_out = true;
                        return Ok(PooledConnection::Memory {
                            conn: Some(conn),
                            pool: inner.clone(),
                        });
                    }
                    let wait_res = inner.available.wait_until(&mut state, deadline);
                    if wait_res.timed_out() && state.conn.is_none() {
                        return Err(RustyAlchemyError::Operational(
                            "In-memory connection checkout timed out".to_string(),
                        ));
                    }
                }
            }
            Self::File(inner) => {
                let max_total = inner.config.pool_size + inner.config.max_overflow;
                let timeout = Duration::from_secs(inner.config.pool_timeout_secs);
                let deadline = std::time::Instant::now() + timeout;
                let mut state = inner.state.lock();

                loop {
                    if state.disposed {
                        return Err(RustyAlchemyError::Operational(
                            "Engine pool has been disposed".to_string(),
                        ));
                    }
                    if let Some(conn) = state.idle.pop() {
                        state.checked_out += 1;
                        return Ok(PooledConnection::File {
                            conn: Some(conn),
                            pool: inner.clone(),
                        });
                    }
                    if state.checked_out < max_total {
                        state.checked_out += 1;
                        drop(state);
                        match open_file_connection(&inner.path, &inner.config) {
                            Ok(conn) => {
                                return Ok(PooledConnection::File {
                                    conn: Some(conn),
                                    pool: inner.clone(),
                                });
                            }
                            Err(e) => {
                                let mut state = inner.state.lock();
                                state.checked_out = state.checked_out.saturating_sub(1);
                                inner.available.notify_one();
                                return Err(e);
                            }
                        }
                    }

                    let wait_res = inner.available.wait_until(&mut state, deadline);
                    if wait_res.timed_out()
                        && state.idle.is_empty()
                        && state.checked_out >= max_total
                    {
                        return Err(RustyAlchemyError::Operational(format!(
                            "QueuePool limit of size {} overflow {} reached, connection timed out",
                            inner.config.pool_size, inner.config.max_overflow
                        )));
                    }
                }
            }
        }
    }

    pub fn dispose(&self) {
        match self {
            Self::Memory(inner) => {
                let mut state = inner.state.lock();
                state.disposed = true;
                state.conn = None;
                inner.available.notify_all();
            }
            Self::File(inner) => {
                let mut state = inner.state.lock();
                state.disposed = true;
                state.idle.clear();
                inner.available.notify_all();
            }
        }
    }

    pub fn pool_status(&self) -> (usize, usize) {
        match self {
            Self::Memory(inner) => {
                let state = inner.state.lock();
                (
                    usize::from(state.conn.is_some()),
                    usize::from(state.checked_out),
                )
            }
            Self::File(inner) => {
                let state = inner.state.lock();
                (state.idle.len(), state.checked_out)
            }
        }
    }

    pub fn is_memory(&self) -> bool {
        matches!(self, Self::Memory(_))
    }

    pub fn config(&self) -> &PoolConfig {
        match self {
            Self::Memory(inner) => &inner.config,
            Self::File(inner) => &inner.config,
        }
    }
}

pub enum PooledConnection {
    Memory {
        conn: Option<RusqliteConn>,
        pool: Arc<MemoryPoolInner>,
    },
    File {
        conn: Option<RusqliteConn>,
        pool: Arc<FilePoolInner>,
    },
}

impl PooledConnection {
    pub fn as_conn(&self) -> &RusqliteConn {
        match self {
            Self::Memory { conn, .. } | Self::File { conn, .. } => {
                conn.as_ref().expect("connection already closed")
            }
        }
    }

    pub fn as_conn_mut(&mut self) -> &mut RusqliteConn {
        match self {
            Self::Memory { conn, .. } | Self::File { conn, .. } => {
                conn.as_mut().expect("connection already closed")
            }
        }
    }

    pub fn release(&mut self) {
        match self {
            Self::Memory { conn, pool } => {
                if let Some(c) = conn.take() {
                    if !c.is_autocommit() {
                        let _ = c.execute_batch("ROLLBACK");
                    }
                    let mut state = pool.state.lock();
                    state.checked_out = false;
                    if !state.disposed {
                        state.conn = Some(c);
                    }
                    pool.available.notify_one();
                }
            }
            Self::File { conn, pool } => {
                if let Some(c) = conn.take() {
                    if !c.is_autocommit() {
                        let _ = c.execute_batch("ROLLBACK");
                    }
                    let mut state = pool.state.lock();
                    state.checked_out = state.checked_out.saturating_sub(1);
                    if !state.disposed && state.idle.len() < pool.config.pool_size {
                        state.idle.push(c);
                    }
                    pool.available.notify_one();
                }
            }
        }
    }
}

impl Drop for PooledConnection {
    fn drop(&mut self) {
        self.release();
    }
}

fn open_file_connection(path: &Path, config: &PoolConfig) -> Result<RusqliteConn> {
    let flags = OpenFlags::SQLITE_OPEN_READ_WRITE
        | OpenFlags::SQLITE_OPEN_CREATE
        | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let conn = RusqliteConn::open_with_flags(path, flags)?;
    configure_sqlite_connection(&conn, config, true)?;
    Ok(conn)
}

fn configure_sqlite_connection(
    conn: &RusqliteConn,
    config: &PoolConfig,
    allow_wal: bool,
) -> Result<()> {
    conn.busy_timeout(Duration::from_millis(config.busy_timeout_ms))?;
    let fk = if config.foreign_keys { "ON" } else { "OFF" };
    conn.execute_batch(&format!("PRAGMA foreign_keys = {fk};"))?;
    if allow_wal && config.wal_mode {
        let _ = conn.pragma_update(None, "journal_mode", "WAL");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn memory_pool_shares_state() {
        let pool = ConnectionPool::new(&SqliteTarget::Memory, PoolConfig::default()).unwrap();
        {
            let c1 = pool.checkout().unwrap();
            c1.as_conn()
                .execute_batch("CREATE TABLE t (x INTEGER); INSERT INTO t VALUES (42);")
                .unwrap();
        }
        let c2 = pool.checkout().unwrap();
        let val: i64 = c2
            .as_conn()
            .query_row("SELECT x FROM t", [], |r| r.get(0))
            .unwrap();
        assert_eq!(val, 42);
    }

    #[test]
    fn file_pool_rolls_back_dirty_transaction_on_return() {
        let tmp =
            std::env::temp_dir().join(format!("rusty_alchemy_pool_test_{}.db", std::process::id()));
        let _ = std::fs::remove_file(&tmp);
        let pool = ConnectionPool::new(
            &SqliteTarget::File(tmp.clone()),
            PoolConfig {
                pool_size: 1,
                max_overflow: 0,
                ..Default::default()
            },
        )
        .unwrap();
        {
            let c = pool.checkout().unwrap();
            c.as_conn()
                .execute_batch("CREATE TABLE t (x INTEGER); BEGIN; INSERT INTO t VALUES (99);")
                .unwrap();
        }
        let c = pool.checkout().unwrap();
        let count: i64 = c
            .as_conn()
            .query_row("SELECT COUNT(*) FROM t", [], |r| r.get(0))
            .unwrap();
        assert_eq!(count, 0);
        drop(c);
        pool.dispose();
        let _ = std::fs::remove_file(&tmp);
    }
}
