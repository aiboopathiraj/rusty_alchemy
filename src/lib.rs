pub mod dialect;
pub mod engine;
pub mod error;
pub mod hydrator;
pub mod result;
pub mod schema;
pub mod sql;
pub mod value;

use pyo3::prelude::*;

use crate::engine::{Connection, Engine};
use crate::error::register_exceptions;
use crate::result::{MappingResult, QueryResult, Row, RowIter, ScalarResult};
use crate::schema::{
    AliasedTable, Column, ColumnCollection, ColumnCollectionIter, ForeignKey, Index, MetaData,
    PySqlType, Table,
};
use crate::sql::stmt::{
    aliased_table, delete, insert, select, union, union_all, update, Delete, Insert, Select,
    Update, CTE,
};
use crate::sql::{
    and_, asc, between, case, cast, desc, distinct, exists, literal, not_, null, or_, sql_false,
    sql_true, text, Expr, FuncNamespace, SqlFunction,
};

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
    m.add_class::<PySqlType>()?;
    m.add_class::<ForeignKey>()?;
    m.add_class::<Index>()?;
    m.add_class::<Column>()?;
    m.add_class::<ColumnCollection>()?;
    m.add_class::<ColumnCollectionIter>()?;
    m.add_class::<Table>()?;
    m.add_class::<AliasedTable>()?;
    m.add_class::<CTE>()?;
    m.add_class::<MetaData>()?;
    m.add_class::<Expr>()?;
    m.add_class::<Select>()?;
    m.add_class::<Insert>()?;
    m.add_class::<Update>()?;
    m.add_class::<Delete>()?;
    m.add_class::<SqlFunction>()?;
    m.add_class::<FuncNamespace>()?;
    m.add("func", FuncNamespace::new())?;
    m.add_function(wrap_pyfunction!(create_engine, m)?)?;
    m.add_function(wrap_pyfunction!(aliased_table, m)?)?;
    m.add_function(wrap_pyfunction!(select, m)?)?;
    m.add_function(wrap_pyfunction!(insert, m)?)?;
    m.add_function(wrap_pyfunction!(update, m)?)?;
    m.add_function(wrap_pyfunction!(delete, m)?)?;
    m.add_function(wrap_pyfunction!(union, m)?)?;
    m.add_function(wrap_pyfunction!(union_all, m)?)?;
    m.add_function(wrap_pyfunction!(and_, m)?)?;
    m.add_function(wrap_pyfunction!(or_, m)?)?;
    m.add_function(wrap_pyfunction!(not_, m)?)?;
    m.add_function(wrap_pyfunction!(asc, m)?)?;
    m.add_function(wrap_pyfunction!(desc, m)?)?;
    m.add_function(wrap_pyfunction!(between, m)?)?;
    m.add_function(wrap_pyfunction!(case, m)?)?;
    m.add_function(wrap_pyfunction!(cast, m)?)?;
    m.add_function(wrap_pyfunction!(distinct, m)?)?;
    m.add_function(wrap_pyfunction!(exists, m)?)?;
    m.add_function(wrap_pyfunction!(null, m)?)?;
    m.add_function(wrap_pyfunction!(sql_true, m)?)?;
    m.add_function(wrap_pyfunction!(sql_false, m)?)?;
    m.add_function(wrap_pyfunction!(literal, m)?)?;
    m.add_function(wrap_pyfunction!(text, m)?)?;
    Ok(())
}
