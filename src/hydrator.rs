use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString};
use pyo3::IntoPyObjectExt;

use crate::value::SqlValue;

pub struct HydrationFlags<'a> {
    pub bool_cols: &'a [bool],
    pub json_cols: &'a [bool],
    pub datetime_cols: &'a [bool],
    pub date_cols: &'a [bool],
    pub uuid_cols: &'a [bool],
}

pub fn hydrate_model_instances(
    py: Python<'_>,
    model_cls: &Bound<'_, PyAny>,
    columns: &[String],
    rows: &[Vec<SqlValue>],
    flags: HydrationFlags<'_>,
    db_ref: Option<&Bound<'_, PyAny>>,
) -> PyResult<Vec<Py<PyAny>>> {
    if rows.is_empty() {
        return Ok(Vec::new());
    }

    let object_new = py
        .import("builtins")?
        .getattr("object")?
        .getattr("__new__")?;

    let py_col_names: Vec<Bound<'_, PyString>> =
        columns.iter().map(|c| PyString::new(py, c)).collect();
    let db_attr_key = PyString::new(py, "_ra_db");

    let json_loads = if flags.json_cols.iter().any(|&b| b) {
        Some(py.import("json")?.getattr("loads")?)
    } else {
        None
    };
    let dt_fromisoformat = if flags.datetime_cols.iter().any(|&b| b) {
        Some(
            py.import("datetime")?
                .getattr("datetime")?
                .getattr("fromisoformat")?,
        )
    } else {
        None
    };
    let date_fromisoformat = if flags.date_cols.iter().any(|&b| b) {
        Some(
            py.import("datetime")?
                .getattr("date")?
                .getattr("fromisoformat")?,
        )
    } else {
        None
    };
    let uuid_ctor = if flags.uuid_cols.iter().any(|&b| b) {
        Some(py.import("uuid")?.getattr("UUID")?)
    } else {
        None
    };

    let mut instances = Vec::with_capacity(rows.len());
    for row in rows {
        let inst = object_new.call1((model_cls,))?;
        let dict_obj = inst.getattr("__dict__")?;
        let dict = dict_obj.cast::<PyDict>()?;

        for (idx, val) in row.iter().enumerate() {
            let Some(key) = py_col_names.get(idx) else {
                continue;
            };
            let is_bool = flags.bool_cols.get(idx).copied().unwrap_or(false);
            let is_json = flags.json_cols.get(idx).copied().unwrap_or(false);
            let is_dt = flags.datetime_cols.get(idx).copied().unwrap_or(false);
            let is_date = flags.date_cols.get(idx).copied().unwrap_or(false);
            let is_uuid = flags.uuid_cols.get(idx).copied().unwrap_or(false);

            let py_val = if is_bool {
                match val {
                    SqlValue::Null => py.None(),
                    SqlValue::Bool(b) => (*b).into_py_any(py)?,
                    SqlValue::Integer(i) => (*i != 0).into_py_any(py)?,
                    other => other.to_py(py)?,
                }
            } else if is_json {
                match (val, &json_loads) {
                    (SqlValue::Text(s), Some(loads)) => loads.call1((s.as_str(),))?.unbind(),
                    _ => val.to_py(py)?,
                }
            } else if is_dt {
                match (val, &dt_fromisoformat) {
                    (SqlValue::Text(s), Some(parse)) => parse.call1((s.as_str(),))?.unbind(),
                    _ => val.to_py(py)?,
                }
            } else if is_date {
                match (val, &date_fromisoformat) {
                    (SqlValue::Text(s), Some(parse)) => parse.call1((s.as_str(),))?.unbind(),
                    _ => val.to_py(py)?,
                }
            } else if is_uuid {
                match (val, &uuid_ctor) {
                    (SqlValue::Text(s), Some(ctor)) => ctor.call1((s.as_str(),))?.unbind(),
                    _ => val.to_py(py)?,
                }
            } else {
                val.to_py(py)?
            };

            dict.set_item(key, py_val)?;
        }

        if let Some(db) = db_ref {
            if !db.is_none() {
                dict.set_item(&db_attr_key, db)?;
            }
        }

        instances.push(inst.unbind());
    }

    Ok(instances)
}
