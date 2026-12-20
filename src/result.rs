use std::sync::Arc;

use pyo3::exceptions::{PyAttributeError, PyIndexError, PyKeyError, PyTypeError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PySlice, PyString, PyTuple};

use crate::error::RustyAlchemyError;
use crate::hydrator::{hydrate_model_instances, HydrationFlags};
use crate::value::SqlValue;

#[pyclass(name = "Row", module = "rusty_alchemy._core")]
#[derive(Clone)]
pub struct Row {
    columns: Arc<Vec<String>>,
    values: Vec<SqlValue>,
}

impl Row {
    pub fn new(columns: Arc<Vec<String>>, values: Vec<SqlValue>) -> Self {
        Self { columns, values }
    }

    pub fn values(&self) -> &[SqlValue] {
        &self.values
    }

    pub fn columns(&self) -> &[String] {
        &self.columns
    }
}

#[pymethods]
impl Row {
    pub fn __len__(&self) -> usize {
        self.values.len()
    }

    pub fn __getitem__(&self, py: Python<'_>, key: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        if let Ok(idx) = key.extract::<isize>() {
            let len = self.values.len() as isize;
            let resolved = if idx < 0 { len + idx } else { idx };
            if resolved < 0 || resolved >= len {
                return Err(PyIndexError::new_err("Row index out of range"));
            }
            return self.values[resolved as usize].to_py(py);
        }
        if let Ok(slice) = key.cast::<PySlice>() {
            let indices = slice.indices(self.values.len() as isize)?;
            let mut items = Vec::with_capacity(indices.slicelength);
            let mut curr = indices.start;
            for _ in 0..indices.slicelength {
                items.push(self.values[curr as usize].to_py(py)?);
                curr += indices.step;
            }
            return Ok(PyTuple::new(py, items)?.into_any().unbind());
        }
        if let Ok(name) = key.extract::<&str>() {
            if let Some(pos) = self.columns.iter().position(|c| c == name) {
                return self.values[pos].to_py(py);
            }
            return Err(PyKeyError::new_err(format!(
                "Column '{name}' not found in Row"
            )));
        }
        Err(PyTypeError::new_err(
            "Row indices must be integers, slices, or column name strings",
        ))
    }

    pub fn __getattr__(&self, py: Python<'_>, name: &str) -> PyResult<Py<PyAny>> {
        if let Some(pos) = self.columns.iter().position(|c| c == name) {
            return self.values[pos].to_py(py);
        }
        Err(PyAttributeError::new_err(format!(
            "'Row' object has no attribute '{name}'"
        )))
    }

    pub fn __iter__(slf: PyRef<'_, Self>) -> RowIter {
        RowIter {
            values: slf.values.clone(),
            pos: 0,
        }
    }

    #[getter]
    pub fn _fields<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
        let items: Vec<Bound<'py, PyString>> =
            self.columns.iter().map(|s| PyString::new(py, s)).collect();
        PyTuple::new(py, items)
    }

    #[getter]
    pub fn _mapping<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let dict = PyDict::new(py);
        for (col, val) in self.columns.iter().zip(self.values.iter()) {
            dict.set_item(col, val.to_py(py)?)?;
        }
        Ok(dict)
    }

    pub fn _asdict<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        self._mapping(py)
    }

    pub fn __eq__(&self, other: &Bound<'_, PyAny>) -> PyResult<bool> {
        if let Ok(other_row) = other.extract::<PyRef<'_, Row>>() {
            return Ok(self.values == other_row.values);
        }
        if let Ok(tuple) = other.cast::<PyTuple>() {
            if tuple.len() != self.values.len() {
                return Ok(false);
            }
            for (val, py_item) in self.values.iter().zip(tuple.iter()) {
                if SqlValue::from_py(&py_item).ok().as_ref() != Some(val) {
                    return Ok(false);
                }
            }
            return Ok(true);
        }
        Ok(false)
    }

    pub fn __repr__(&self, py: Python<'_>) -> PyResult<String> {
        let mut parts = Vec::with_capacity(self.values.len());
        for (col, val) in self.columns.iter().zip(self.values.iter()) {
            let py_v = val.to_py(py)?;
            let repr = py_v.bind(py).repr()?.extract::<String>()?;
            parts.push(format!("{col}={repr}"));
        }
        Ok(format!("Row({})", parts.join(", ")))
    }
}

#[pyclass(module = "rusty_alchemy._core")]
pub struct RowIter {
    values: Vec<SqlValue>,
    pos: usize,
}

#[pymethods]
impl RowIter {
    pub fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }

    pub fn __next__(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        if self.pos >= self.values.len() {
            return Ok(None);
        }
        let py_val = self.values[self.pos].to_py(py)?;
        self.pos += 1;
        Ok(Some(py_val))
    }
}

#[pyclass(name = "Result", module = "rusty_alchemy._core")]
pub struct QueryResult {
    columns: Arc<Vec<String>>,
    rows: Vec<Vec<SqlValue>>,
    pos: usize,
    rowcount: i64,
    lastrowid: Option<i64>,
}

impl QueryResult {
    pub fn empty(rowcount: i64, lastrowid: Option<i64>) -> Self {
        Self {
            columns: Arc::new(Vec::new()),
            rows: Vec::new(),
            pos: 0,
            rowcount,
            lastrowid,
        }
    }

    pub fn with_rows(
        columns: Vec<String>,
        rows: Vec<Vec<SqlValue>>,
        rowcount: i64,
        lastrowid: Option<i64>,
    ) -> Self {
        Self {
            columns: Arc::new(columns),
            rows,
            pos: 0,
            rowcount,
            lastrowid,
        }
    }
}

#[pymethods]
impl QueryResult {
    #[getter]
    pub fn rowcount(&self) -> i64 {
        self.rowcount
    }

    #[getter]
    pub fn lastrowid(&self) -> Option<i64> {
        self.lastrowid
    }

    pub fn keys(&self) -> Vec<String> {
        (*self.columns).clone()
    }

    pub fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }

    pub fn __next__(&mut self) -> Option<Row> {
        if self.pos >= self.rows.len() {
            return None;
        }
        let row = Row::new(self.columns.clone(), self.rows[self.pos].clone());
        self.pos += 1;
        Some(row)
    }

    pub fn all(&mut self) -> Vec<Row> {
        let out = self.rows[self.pos..]
            .iter()
            .map(|r| Row::new(self.columns.clone(), r.clone()))
            .collect();
        self.pos = self.rows.len();
        out
    }

    pub fn first(&mut self) -> Option<Row> {
        if self.pos >= self.rows.len() {
            return None;
        }
        let row = Row::new(self.columns.clone(), self.rows[self.pos].clone());
        self.pos = self.rows.len();
        Some(row)
    }

    pub fn one(&mut self) -> PyResult<Row> {
        let remaining = self.rows.len().saturating_sub(self.pos);
        if remaining == 0 {
            return Err(RustyAlchemyError::NoResultFound(
                "No row was found when one was required".to_string(),
            )
            .into());
        }
        if remaining > 1 {
            return Err(RustyAlchemyError::MultipleResultsFound(format!(
                "Multiple rows ({remaining}) were found when one was required"
            ))
            .into());
        }
        let row = Row::new(self.columns.clone(), self.rows[self.pos].clone());
        self.pos = self.rows.len();
        Ok(row)
    }

    pub fn one_or_none(&mut self) -> PyResult<Option<Row>> {
        let remaining = self.rows.len().saturating_sub(self.pos);
        if remaining == 0 {
            return Ok(None);
        }
        if remaining > 1 {
            return Err(RustyAlchemyError::MultipleResultsFound(format!(
                "Multiple rows ({remaining}) were found when one or none was required"
            ))
            .into());
        }
        let row = Row::new(self.columns.clone(), self.rows[self.pos].clone());
        self.pos = self.rows.len();
        Ok(Some(row))
    }

    pub fn scalar(&mut self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        match self.first() {
            Some(row) if !row.values.is_empty() => row.values[0].to_py(py),
            _ => Ok(py.None()),
        }
    }

    pub fn scalar_one(&mut self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let row = self.one()?;
        if row.values.is_empty() {
            return Ok(py.None());
        }
        row.values[0].to_py(py)
    }

    pub fn scalar_one_or_none(&mut self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        match self.one_or_none()? {
            Some(row) if !row.values.is_empty() => row.values[0].to_py(py),
            _ => Ok(py.None()),
        }
    }

    pub fn scalars(&mut self) -> ScalarResult {
        let values = self.rows[self.pos..]
            .iter()
            .map(|r| r.first().cloned().unwrap_or(SqlValue::Null))
            .collect();
        self.pos = self.rows.len();
        ScalarResult { values, pos: 0 }
    }

    pub fn mappings(&mut self) -> MappingResult {
        let rows = self.rows[self.pos..].to_vec();
        self.pos = self.rows.len();
        MappingResult {
            columns: self.columns.clone(),
            rows,
            pos: 0,
        }
    }

    pub fn tuples<'py>(&mut self, py: Python<'py>) -> PyResult<Vec<Bound<'py, PyTuple>>> {
        let mut out = Vec::with_capacity(self.rows.len().saturating_sub(self.pos));
        for row in &self.rows[self.pos..] {
            let mut items = Vec::with_capacity(row.len());
            for v in row {
                items.push(v.to_py(py)?);
            }
            out.push(PyTuple::new(py, items)?);
        }
        self.pos = self.rows.len();
        Ok(out)
    }

    #[pyo3(signature = (
        model_cls,
        bool_cols=None,
        json_cols=None,
        datetime_cols=None,
        date_cols=None,
        uuid_cols=None,
        db_ref=None
    ))]
    #[allow(clippy::too_many_arguments)]
    pub fn hydrate_models(
        &mut self,
        py: Python<'_>,
        model_cls: &Bound<'_, PyAny>,
        bool_cols: Option<Vec<bool>>,
        json_cols: Option<Vec<bool>>,
        datetime_cols: Option<Vec<bool>>,
        date_cols: Option<Vec<bool>>,
        uuid_cols: Option<Vec<bool>>,
        db_ref: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Vec<Py<PyAny>>> {
        let b_flags = bool_cols.unwrap_or_else(|| vec![false; self.columns.len()]);
        let j_flags = json_cols.unwrap_or_else(|| vec![false; self.columns.len()]);
        let dt_flags = datetime_cols.unwrap_or_else(|| vec![false; self.columns.len()]);
        let d_flags = date_cols.unwrap_or_else(|| vec![false; self.columns.len()]);
        let u_flags = uuid_cols.unwrap_or_else(|| vec![false; self.columns.len()]);
        let slice = &self.rows[self.pos..];
        let out = hydrate_model_instances(
            py,
            model_cls,
            &self.columns,
            slice,
            HydrationFlags {
                bool_cols: &b_flags,
                json_cols: &j_flags,
                datetime_cols: &dt_flags,
                date_cols: &d_flags,
                uuid_cols: &u_flags,
            },
            db_ref,
        )?;
        self.pos = self.rows.len();
        Ok(out)
    }
}

#[pyclass(name = "ScalarResult", module = "rusty_alchemy._core")]
pub struct ScalarResult {
    values: Vec<SqlValue>,
    pos: usize,
}

#[pymethods]
impl ScalarResult {
    pub fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }

    pub fn __next__(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        if self.pos >= self.values.len() {
            return Ok(None);
        }
        let val = self.values[self.pos].to_py(py)?;
        self.pos += 1;
        Ok(Some(val))
    }

    pub fn all(&mut self, py: Python<'_>) -> PyResult<Vec<Py<PyAny>>> {
        let mut out = Vec::with_capacity(self.values.len().saturating_sub(self.pos));
        for v in &self.values[self.pos..] {
            out.push(v.to_py(py)?);
        }
        self.pos = self.values.len();
        Ok(out)
    }

    pub fn first(&mut self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        if self.pos >= self.values.len() {
            return Ok(py.None());
        }
        let val = self.values[self.pos].to_py(py)?;
        self.pos = self.values.len();
        Ok(val)
    }

    pub fn one(&mut self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let remaining = self.values.len().saturating_sub(self.pos);
        if remaining == 0 {
            return Err(RustyAlchemyError::NoResultFound(
                "No row was found when one was required".to_string(),
            )
            .into());
        }
        if remaining > 1 {
            return Err(RustyAlchemyError::MultipleResultsFound(format!(
                "Multiple rows ({remaining}) were found when one was required"
            ))
            .into());
        }
        let val = self.values[self.pos].to_py(py)?;
        self.pos = self.values.len();
        Ok(val)
    }

    pub fn one_or_none(&mut self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let remaining = self.values.len().saturating_sub(self.pos);
        if remaining == 0 {
            return Ok(py.None());
        }
        if remaining > 1 {
            return Err(RustyAlchemyError::MultipleResultsFound(format!(
                "Multiple rows ({remaining}) were found when one or none was required"
            ))
            .into());
        }
        let val = self.values[self.pos].to_py(py)?;
        self.pos = self.values.len();
        Ok(val)
    }
}

#[pyclass(name = "MappingResult", module = "rusty_alchemy._core")]
pub struct MappingResult {
    columns: Arc<Vec<String>>,
    rows: Vec<Vec<SqlValue>>,
    pos: usize,
}

impl MappingResult {
    fn row_to_dict<'py>(&self, py: Python<'py>, row: &[SqlValue]) -> PyResult<Bound<'py, PyDict>> {
        let dict = PyDict::new(py);
        for (col, val) in self.columns.iter().zip(row.iter()) {
            dict.set_item(col, val.to_py(py)?)?;
        }
        Ok(dict)
    }
}

#[pymethods]
impl MappingResult {
    pub fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }

    pub fn __next__<'py>(&mut self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyDict>>> {
        if self.pos >= self.rows.len() {
            return Ok(None);
        }
        let dict = self.row_to_dict(py, &self.rows[self.pos])?;
        self.pos += 1;
        Ok(Some(dict))
    }

    pub fn all<'py>(&mut self, py: Python<'py>) -> PyResult<Vec<Bound<'py, PyDict>>> {
        let mut out = Vec::with_capacity(self.rows.len().saturating_sub(self.pos));
        for row in &self.rows[self.pos..] {
            out.push(self.row_to_dict(py, row)?);
        }
        self.pos = self.rows.len();
        Ok(out)
    }

    pub fn first<'py>(&mut self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyDict>>> {
        if self.pos >= self.rows.len() {
            return Ok(None);
        }
        let dict = self.row_to_dict(py, &self.rows[self.pos])?;
        self.pos = self.rows.len();
        Ok(Some(dict))
    }

    pub fn one<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let remaining = self.rows.len().saturating_sub(self.pos);
        if remaining == 0 {
            return Err(RustyAlchemyError::NoResultFound(
                "No row was found when one was required".to_string(),
            )
            .into());
        }
        if remaining > 1 {
            return Err(RustyAlchemyError::MultipleResultsFound(format!(
                "Multiple rows ({remaining}) were found when one was required"
            ))
            .into());
        }
        let dict = self.row_to_dict(py, &self.rows[self.pos])?;
        self.pos = self.rows.len();
        Ok(dict)
    }

    pub fn one_or_none<'py>(&mut self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyDict>>> {
        let remaining = self.rows.len().saturating_sub(self.pos);
        if remaining == 0 {
            return Ok(None);
        }
        if remaining > 1 {
            return Err(RustyAlchemyError::MultipleResultsFound(format!(
                "Multiple rows ({remaining}) were found when one or none was required"
            ))
            .into());
        }
        let dict = self.row_to_dict(py, &self.rows[self.pos])?;
        self.pos = self.rows.len();
        Ok(Some(dict))
    }
}
