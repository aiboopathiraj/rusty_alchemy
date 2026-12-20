pub mod dialect;
pub mod engine;
pub mod error;
pub mod result;
pub mod value;

use pyo3::prelude::*;

use crate::engine::{Connection, Engine};
use crate::error::register_exceptions;
use crate::result::{MappingResult, QueryResult, Row, RowIter, ScalarResult};

#[pyfunction]
#[pyo3(signature = (url, *, echo=false, pool_size=5, max_overflow=10, foreign_keys=true, wal_mode=true))]
pub fn create_engine(
    url: &str,
    echo: bool,
    pool_size: usize,
    max_overflow: usize,
    foreign_keys: bool,
    wal_mode: bool,
) -> PyResult<Engine> {
    Engine::new(url, echo, pool_size, max_overflow, foreign_keys, wal_mode)
}

#[pymodule]
fn _core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exceptions(m)?;
    m.add_class::<Engine>()?;
    m.add_class::<Connection>()?;
    m.add_class::<QueryResult>()?;
    m.add_class::<Row>()?;
    m.add_class::<RowIter>()?;
    m.add_class::<ScalarResult>()?;
    m.add_class::<MappingResult>()?;
    m.add_function(wrap_pyfunction!(create_engine, m)?)?;
    Ok(())
}
