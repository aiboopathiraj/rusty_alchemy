use pyo3::exceptions::PyTypeError;
use pyo3::prelude::*;
use pyo3::types::{
    PyBool, PyByteArray, PyBytes, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple,
};
use pyo3::IntoPyObjectExt;
use rusqlite::types::{ToSqlOutput, Value as RusqliteValue, ValueRef};
use rusqlite::ToSql;

#[derive(Clone, Debug, PartialEq)]
pub enum SqlValue {
    Null,
    Bool(bool),
    Integer(i64),
    Real(f64),
    Text(String),
    Blob(Vec<u8>),
}

impl SqlValue {
    pub fn to_py(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        match self {
            SqlValue::Null => Ok(py.None()),
            SqlValue::Bool(b) => (*b).into_py_any(py),
            SqlValue::Integer(i) => (*i).into_py_any(py),
            SqlValue::Real(f) => (*f).into_py_any(py),
            SqlValue::Text(s) => s.as_str().into_py_any(py),
            SqlValue::Blob(b) => PyBytes::new(py, b).into_py_any(py),
        }
    }

    pub fn from_sqlite_ref(val: ValueRef<'_>) -> Self {
        match val {
            ValueRef::Null => SqlValue::Null,
            ValueRef::Integer(i) => SqlValue::Integer(i),
            ValueRef::Real(f) => SqlValue::Real(f),
            ValueRef::Text(bytes) => SqlValue::Text(String::from_utf8_lossy(bytes).into_owned()),
            ValueRef::Blob(bytes) => SqlValue::Blob(bytes.to_vec()),
        }
    }

    pub fn from_py(obj: &Bound<'_, PyAny>) -> PyResult<Self> {
        if obj.is_none() {
            return Ok(SqlValue::Null);
        }
        // Check bool before int because Python's bool subclasses int.
        if obj.is_instance_of::<PyBool>() {
            return Ok(SqlValue::Bool(obj.extract::<bool>()?));
        }
        if obj.is_instance_of::<PyInt>() {
            return Ok(SqlValue::Integer(obj.extract::<i64>()?));
        }
        if obj.is_instance_of::<PyFloat>() {
            return Ok(SqlValue::Real(obj.extract::<f64>()?));
        }
        if obj.is_instance_of::<PyString>() {
            return Ok(SqlValue::Text(obj.extract::<String>()?));
        }
        if obj.is_instance_of::<PyBytes>() {
            return Ok(SqlValue::Blob(obj.extract::<Vec<u8>>()?));
        }
        if obj.is_instance_of::<PyByteArray>() {
            let b: Vec<u8> = obj.extract()?;
            return Ok(SqlValue::Blob(b));
        }
        // Support datetime / date / time via isoformat()
        if let Ok(iso) = obj.call_method0("isoformat") {
            if let Ok(s) = iso.extract::<String>() {
                return Ok(SqlValue::Text(s));
            }
        }
        // Support dict / list for JSON columns
        if obj.is_instance_of::<PyDict>() || obj.is_instance_of::<PyList>() {
            let py = obj.py();
            let dumped = py.import("json")?.call_method1("dumps", (obj,))?;
            return Ok(SqlValue::Text(dumped.extract::<String>()?));
        }
        // Support UUID
        if obj.get_type().name().is_ok_and(|n| n == "UUID") {
            return Ok(SqlValue::Text(obj.str()?.extract::<String>()?));
        }
        Err(PyTypeError::new_err(format!(
            "Unsupported SQL parameter type: {}",
            obj.get_type().name()?
        )))
    }
}

impl ToSql for SqlValue {
    fn to_sql(&self) -> rusqlite::Result<ToSqlOutput<'_>> {
        let out = match self {
            SqlValue::Null => ToSqlOutput::Owned(RusqliteValue::Null),
            SqlValue::Bool(b) => ToSqlOutput::Owned(RusqliteValue::Integer(i64::from(*b))),
            SqlValue::Integer(i) => ToSqlOutput::Owned(RusqliteValue::Integer(*i)),
            SqlValue::Real(f) => ToSqlOutput::Owned(RusqliteValue::Real(*f)),
            SqlValue::Text(s) => ToSqlOutput::Borrowed(ValueRef::Text(s.as_bytes())),
            SqlValue::Blob(b) => ToSqlOutput::Borrowed(ValueRef::Blob(b.as_slice())),
        };
        Ok(out)
    }
}

#[derive(Clone, Debug)]
pub enum BoundParams {
    Positional(Vec<SqlValue>),
    Named(Vec<(String, SqlValue)>),
}

impl Default for BoundParams {
    fn default() -> Self {
        BoundParams::Positional(Vec::new())
    }
}

impl BoundParams {
    pub fn from_py(obj: Option<&Bound<'_, PyAny>>) -> PyResult<Self> {
        let Some(val) = obj else {
            return Ok(BoundParams::Positional(Vec::new()));
        };
        if val.is_none() {
            return Ok(BoundParams::Positional(Vec::new()));
        }
        if let Ok(dict) = val.cast::<PyDict>() {
            let mut pairs = Vec::with_capacity(dict.len());
            for (k, v) in dict.iter() {
                let key = k.extract::<String>()?;
                let sql_val = SqlValue::from_py(&v)?;
                pairs.push((key, sql_val));
            }
            return Ok(BoundParams::Named(pairs));
        }
        if let Ok(list) = val.cast::<PyList>() {
            let mut items = Vec::with_capacity(list.len());
            for item in list.iter() {
                items.push(SqlValue::from_py(&item)?);
            }
            return Ok(BoundParams::Positional(items));
        }
        if let Ok(tuple) = val.cast::<PyTuple>() {
            let mut items = Vec::with_capacity(tuple.len());
            for item in tuple.iter() {
                items.push(SqlValue::from_py(&item)?);
            }
            return Ok(BoundParams::Positional(items));
        }
        // Fallback: any iterable (e.g., generator)
        let mut items = Vec::new();
        for item in val.try_iter()? {
            items.push(SqlValue::from_py(&item?)?);
        }
        Ok(BoundParams::Positional(items))
    }
}
