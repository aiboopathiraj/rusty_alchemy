use std::collections::HashSet;
use std::sync::Arc;

use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple};

use crate::error::RustyAlchemyError;
use crate::schema::Table;
use crate::sql::compiler::{
    compile_delete_cached, compile_insert_cached, compile_select_cached, compile_update_cached,
};
use crate::sql::{
    extract_expr_node, extract_expr_with_tables, BinaryOp, ColumnRef, Expr, ExprNode,
};
use crate::value::SqlValue;

#[derive(Clone, Debug)]
pub struct JoinSpec {
    pub table: Table,
    pub on_clause: ExprNode,
    pub is_outer: bool,
}

#[pyclass(name = "Select", module = "rusty_alchemy._core")]
#[derive(Clone)]
pub struct Select {
    pub columns: Vec<ExprNode>,
    pub from_tables: Vec<Table>,
    pub referenced_tables: Vec<Table>,
    pub joins: Vec<JoinSpec>,
    pub where_clauses: Vec<ExprNode>,
    pub group_by: Vec<ExprNode>,
    pub having: Vec<ExprNode>,
    pub order_by: Vec<ExprNode>,
    pub limit: Option<i64>,
    pub offset: Option<i64>,
    pub distinct: bool,
    pub unions: Vec<(bool, Select)>,
    pub includes: Vec<String>,
    pub orm_model: Option<Arc<Py<PyAny>>>,
}

impl Select {
    fn known_tables(&self) -> Vec<&Table> {
        let mut out: Vec<&Table> = if !self.from_tables.is_empty() {
            self.from_tables.iter().collect()
        } else {
            self.referenced_tables.iter().collect()
        };
        for j in &self.joins {
            out.push(&j.table);
        }
        out
    }

    fn infer_join_condition(&self, target: &Table) -> PyResult<ExprNode> {
        let existing = self.known_tables();
        let mut matches = Vec::new();

        // Check foreign keys on target pointing to existing tables
        for col in &target.inner.columns {
            if let Some(fk) = col.foreign_key() {
                if let Some((ref_table, ref_col)) = fk.target_parts() {
                    if existing.iter().any(|t| t.name() == ref_table) {
                        matches.push(ExprNode::Binary {
                            left: Box::new(ExprNode::Column(ColumnRef {
                                table: Some(target.name().to_string()),
                                column: col.name(),
                            })),
                            op: BinaryOp::Eq,
                            right: Box::new(ExprNode::Column(ColumnRef {
                                table: Some(ref_table.to_string()),
                                column: ref_col.to_string(),
                            })),
                        });
                    }
                }
            }
        }

        // Check foreign keys on existing tables pointing to target
        for ext in &existing {
            for col in &ext.inner.columns {
                if let Some(fk) = col.foreign_key() {
                    if let Some((ref_table, ref_col)) = fk.target_parts() {
                        if ref_table == target.name() {
                            matches.push(ExprNode::Binary {
                                left: Box::new(ExprNode::Column(ColumnRef {
                                    table: Some(ext.name().to_string()),
                                    column: col.name(),
                                })),
                                op: BinaryOp::Eq,
                                right: Box::new(ExprNode::Column(ColumnRef {
                                    table: Some(target.name().to_string()),
                                    column: ref_col.to_string(),
                                })),
                            });
                        }
                    }
                }
            }
        }

        match matches.len() {
            1 => Ok(matches.into_iter().next().expect("1 match")),
            0 => Err(RustyAlchemyError::Argument(format!(
                "Could not infer JOIN ON condition for table '{}'; pass an explicit onclause",
                target.name()
            ))
            .into()),
            _ => Err(RustyAlchemyError::Argument(format!(
                "Ambiguous foreign keys joining table '{}'; pass an explicit onclause",
                target.name()
            ))
            .into()),
        }
    }
}

#[pymethods]
impl Select {
    #[pyo3(signature = (*clauses))]
    pub fn where_(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in clauses.iter() {
            next.where_clauses.push(extract_expr_node(&item)?);
        }
        Ok(next)
    }

    #[pyo3(name = "where", signature = (*clauses))]
    pub fn py_where(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        self.where_(clauses)
    }

    #[pyo3(signature = (*clauses))]
    pub fn filter(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        self.where_(clauses)
    }

    #[pyo3(signature = (target, onclause=None, *, isouter=false))]
    pub fn join(
        &self,
        target: &Bound<'_, PyAny>,
        onclause: Option<&Bound<'_, PyAny>>,
        isouter: bool,
    ) -> PyResult<Self> {
        let table = extract_table(target)?;
        let mut next = self.clone();
        if next.from_tables.is_empty() {
            for ref_t in &next.referenced_tables {
                if ref_t.name() != table.name() {
                    next.from_tables.push(ref_t.clone());
                }
            }
        }
        let on_node = match onclause {
            Some(oc) if !oc.is_none() => extract_expr_node(oc)?,
            _ => next.infer_join_condition(&table)?,
        };
        next.joins.push(JoinSpec {
            table,
            on_clause: on_node,
            is_outer: isouter,
        });
        Ok(next)
    }

    pub fn select_from(&self, target: &Bound<'_, PyAny>) -> PyResult<Self> {
        let table = extract_table(target)?;
        let mut next = self.clone();
        if !next.from_tables.iter().any(|t| t.name() == table.name()) {
            next.from_tables.push(table);
        }
        Ok(next)
    }

    #[pyo3(signature = (target, onclause=None))]
    pub fn outerjoin(
        &self,
        target: &Bound<'_, PyAny>,
        onclause: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Self> {
        self.join(target, onclause, true)
    }

    #[pyo3(signature = (*clauses))]
    pub fn order_by(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in clauses.iter() {
            next.order_by.push(extract_expr_node(&item)?);
        }
        Ok(next)
    }

    #[pyo3(signature = (*clauses))]
    pub fn group_by(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in clauses.iter() {
            next.group_by.push(extract_expr_node(&item)?);
        }
        Ok(next)
    }

    #[pyo3(signature = (*clauses))]
    pub fn having(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in clauses.iter() {
            next.having.push(extract_expr_node(&item)?);
        }
        Ok(next)
    }

    pub fn limit(&self, value: Option<i64>) -> Self {
        let mut next = self.clone();
        next.limit = value;
        next
    }

    pub fn offset(&self, value: Option<i64>) -> Self {
        let mut next = self.clone();
        next.offset = value;
        next
    }

    pub fn distinct(&self) -> Self {
        let mut next = self.clone();
        next.distinct = true;
        next
    }

    #[pyo3(signature = (*relations))]
    pub fn include(&self, relations: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for rel in relations.iter() {
            if let Ok(name) = rel.extract::<String>() {
                next.includes.push(name);
            } else if let Ok(name_attr) = rel.getattr("name") {
                next.includes.push(name_attr.extract::<String>()?);
            } else {
                return Err(RustyAlchemyError::Argument(format!(
                    "Invalid include() target: {}",
                    rel.repr()?
                ))
                .into());
            }
        }
        Ok(next)
    }

    #[pyo3(signature = (*opts))]
    pub fn options(&self, opts: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for opt in opts.iter() {
            if let Ok(name) = opt.extract::<String>() {
                next.includes.push(name);
            } else if let Ok(tuple) = opt.cast::<PyTuple>() {
                for item in tuple.iter() {
                    if let Ok(n) = item.extract::<String>() {
                        next.includes.push(n);
                    } else if let Ok(name_attr) = item.getattr("name") {
                        next.includes.push(name_attr.extract::<String>()?);
                    }
                }
            } else if let Ok(name_attr) = opt.getattr("name") {
                next.includes.push(name_attr.extract::<String>()?);
            } else {
                return Err(RustyAlchemyError::Argument(format!(
                    "Invalid options() argument: {}",
                    opt.repr()?
                ))
                .into());
            }
        }
        Ok(next)
    }

    #[pyo3(signature = (*others))]
    pub fn union(&self, others: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in others.iter() {
            let sel = item.extract::<PyRef<'_, Select>>()?.clone();
            next.unions.push((false, sel));
        }
        Ok(next)
    }

    #[pyo3(signature = (*others))]
    pub fn union_all(&self, others: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in others.iter() {
            let sel = item.extract::<PyRef<'_, Select>>()?.clone();
            next.unions.push((true, sel));
        }
        Ok(next)
    }

    pub fn scalar_subquery(&self) -> PyResult<Expr> {
        let compiled = compile_select_cached(self, None)?;
        Ok(Expr::new(ExprNode::Subquery {
            sql: compiled.sql,
            params: compiled.params,
        }))
    }

    pub fn exists(&self) -> PyResult<Expr> {
        let compiled = compile_select_cached(self, None)?;
        Ok(Expr::new(ExprNode::Exists {
            sql: compiled.sql,
            params: compiled.params,
        }))
    }

    #[getter]
    pub fn _orm_model(&self, py: Python<'_>) -> Option<Py<PyAny>> {
        self.orm_model.as_ref().map(|m| m.clone_ref(py))
    }

    #[getter]
    pub fn _includes(&self) -> Vec<String> {
        self.includes.clone()
    }

    pub fn compile(&self, py: Python<'_>) -> PyResult<(String, Vec<Py<PyAny>>)> {
        let compiled = compile_select_cached(self, None)?;
        let mut py_params = Vec::with_capacity(compiled.params.len());
        for p in &compiled.params {
            py_params.push(p.to_py(py)?);
        }
        Ok((compiled.sql, py_params))
    }

    pub fn __repr__(&self) -> String {
        match compile_select_cached(self, None) {
            Ok(c) => format!("Select({:?})", c.sql),
            Err(_) => "Select(<uncompiled>)".to_string(),
        }
    }
}

#[pyclass(name = "Insert", module = "rusty_alchemy._core")]
#[derive(Clone)]
pub struct Insert {
    pub table: Table,
    pub values: Option<Vec<(String, ExprNode)>>,
    pub returning: Vec<ExprNode>,
}

#[pymethods]
impl Insert {
    #[pyo3(signature = (mapping=None, **kwargs))]
    pub fn values(
        &self,
        mapping: Option<&Bound<'_, PyDict>>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Self> {
        let pairs = extract_value_pairs(mapping, kwargs)?;
        let mut next = self.clone();
        next.values = Some(pairs);
        Ok(next)
    }

    #[pyo3(signature = (*cols))]
    pub fn returning(&self, cols: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in cols.iter() {
            next.returning.push(extract_expr_node(&item)?);
        }
        Ok(next)
    }

    pub fn compile(&self, py: Python<'_>) -> PyResult<(String, Vec<Py<PyAny>>)> {
        let compiled = compile_insert_cached(self, None)?;
        let mut py_params = Vec::with_capacity(compiled.params.len());
        for p in &compiled.params {
            py_params.push(p.to_py(py)?);
        }
        Ok((compiled.sql, py_params))
    }
}

#[pyclass(name = "Update", module = "rusty_alchemy._core")]
#[derive(Clone)]
pub struct Update {
    pub table: Table,
    pub values: Vec<(String, ExprNode)>,
    pub where_clauses: Vec<ExprNode>,
    pub returning: Vec<ExprNode>,
}

#[pymethods]
impl Update {
    #[pyo3(name = "where", signature = (*clauses))]
    pub fn py_where(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in clauses.iter() {
            next.where_clauses.push(extract_expr_node(&item)?);
        }
        Ok(next)
    }

    #[pyo3(signature = (*clauses))]
    pub fn filter(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        self.py_where(clauses)
    }

    #[pyo3(signature = (mapping=None, **kwargs))]
    pub fn values(
        &self,
        mapping: Option<&Bound<'_, PyDict>>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Self> {
        let pairs = extract_value_pairs(mapping, kwargs)?;
        let mut next = self.clone();
        next.values = pairs;
        Ok(next)
    }

    #[pyo3(signature = (*cols))]
    pub fn returning(&self, cols: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in cols.iter() {
            next.returning.push(extract_expr_node(&item)?);
        }
        Ok(next)
    }

    pub fn compile(&self, py: Python<'_>) -> PyResult<(String, Vec<Py<PyAny>>)> {
        let compiled = compile_update_cached(self, None)?;
        let mut py_params = Vec::with_capacity(compiled.params.len());
        for p in &compiled.params {
            py_params.push(p.to_py(py)?);
        }
        Ok((compiled.sql, py_params))
    }
}

#[pyclass(name = "Delete", module = "rusty_alchemy._core")]
#[derive(Clone)]
pub struct Delete {
    pub table: Table,
    pub where_clauses: Vec<ExprNode>,
    pub returning: Vec<ExprNode>,
}

#[pymethods]
impl Delete {
    #[pyo3(name = "where", signature = (*clauses))]
    pub fn py_where(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in clauses.iter() {
            next.where_clauses.push(extract_expr_node(&item)?);
        }
        Ok(next)
    }

    #[pyo3(signature = (*clauses))]
    pub fn filter(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        self.py_where(clauses)
    }

    #[pyo3(signature = (*cols))]
    pub fn returning(&self, cols: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in cols.iter() {
            next.returning.push(extract_expr_node(&item)?);
        }
        Ok(next)
    }

    pub fn compile(&self, py: Python<'_>) -> PyResult<(String, Vec<Py<PyAny>>)> {
        let compiled = compile_delete_cached(self, None)?;
        let mut py_params = Vec::with_capacity(compiled.params.len());
        for p in &compiled.params {
            py_params.push(p.to_py(py)?);
        }
        Ok((compiled.sql, py_params))
    }
}

pub fn extract_table(obj: &Bound<'_, PyAny>) -> PyResult<Table> {
    if let Ok(table) = obj.extract::<PyRef<'_, Table>>() {
        return Ok(table.clone());
    }
    if let Ok(inner) = obj.getattr("__table__") {
        if let Ok(table) = inner.extract::<PyRef<'_, Table>>() {
            return Ok(table.clone());
        }
    }
    Err(RustyAlchemyError::Argument(format!(
        "Expected a Table or ORM Model class, got {}",
        obj.repr()?
    ))
    .into())
}

fn extract_value_pairs(
    mapping: Option<&Bound<'_, PyDict>>,
    kwargs: Option<&Bound<'_, PyDict>>,
) -> PyResult<Vec<(String, ExprNode)>> {
    let mut pairs = Vec::new();
    if let Some(dict) = mapping {
        for (k, v) in dict.iter() {
            let key = k.extract::<String>()?;
            pairs.push((key, extract_expr_node(&v)?));
        }
    }
    if let Some(kw) = kwargs {
        for (k, v) in kw.iter() {
            let key = k.extract::<String>()?;
            pairs.push((key, extract_expr_node(&v)?));
        }
    }
    Ok(pairs)
}

#[pyfunction]
#[pyo3(signature = (*entities))]
pub fn select(py: Python<'_>, entities: &Bound<'_, PyTuple>) -> PyResult<Select> {
    if entities.is_empty() {
        return Err(RustyAlchemyError::Argument(
            "select() requires at least one table, model, or column expression".to_string(),
        )
        .into());
    }

    let mut columns = Vec::new();
    let mut from_tables = Vec::new();
    let mut referenced_tables = Vec::new();
    let mut seen_tables = HashSet::new();
    let mut seen_refs = HashSet::new();
    let mut orm_model: Option<Arc<Py<PyAny>>> = None;
    let mut single_model_candidate = entities.len() == 1;

    for item in entities.iter() {
        if let Ok(table) = item.extract::<PyRef<'_, Table>>() {
            single_model_candidate = false;
            if seen_tables.insert(table.name().to_string()) {
                from_tables.push(table.clone());
            }
            for col in &table.inner.columns {
                columns.push(col.to_expr().node);
            }
            continue;
        }
        if let Ok(tbl_attr) = item.getattr("__table__") {
            if let Ok(table) = tbl_attr.extract::<PyRef<'_, Table>>() {
                if single_model_candidate && orm_model.is_none() {
                    orm_model = Some(Arc::new(item.clone().unbind()));
                }
                if seen_tables.insert(table.name().to_string()) {
                    from_tables.push(table.clone());
                }
                for col in &table.inner.columns {
                    columns.push(col.to_expr().node);
                }
                continue;
            }
        }
        single_model_candidate = false;
        let (expr_node, expr_tables) = extract_expr_with_tables(&item)?;
        for t in expr_tables {
            if seen_refs.insert(t.name().to_string()) {
                referenced_tables.push(t);
            }
        }
        columns.push(expr_node);
    }

    let _ = py;
    Ok(Select {
        columns,
        from_tables,
        referenced_tables,
        joins: Vec::new(),
        where_clauses: Vec::new(),
        group_by: Vec::new(),
        having: Vec::new(),
        order_by: vec![],
        limit: None,
        offset: None,
        distinct: false,
        unions: Vec::new(),
        includes: Vec::new(),
        orm_model,
    })
}

#[pyfunction]
#[pyo3(signature = (*selects))]
pub fn union(selects: &Bound<'_, PyTuple>) -> PyResult<Select> {
    combine_union(selects, false)
}

#[pyfunction]
#[pyo3(signature = (*selects))]
pub fn union_all(selects: &Bound<'_, PyTuple>) -> PyResult<Select> {
    combine_union(selects, true)
}

fn combine_union(selects: &Bound<'_, PyTuple>, is_all: bool) -> PyResult<Select> {
    if selects.is_empty() {
        return Err(RustyAlchemyError::Argument(
            "union/union_all requires at least one Select statement".to_string(),
        )
        .into());
    }
    let mut iter = selects.iter();
    let mut base = iter
        .next()
        .expect("non-empty")
        .extract::<PyRef<'_, Select>>()?
        .clone();
    for item in iter {
        let s = item.extract::<PyRef<'_, Select>>()?.clone();
        base.unions.push((is_all, s));
    }
    Ok(base)
}

#[pyfunction]
pub fn insert(target: &Bound<'_, PyAny>) -> PyResult<Insert> {
    let table = extract_table(target)?;
    Ok(Insert {
        table,
        values: None,
        returning: Vec::new(),
    })
}

#[pyfunction]
pub fn update(target: &Bound<'_, PyAny>) -> PyResult<Update> {
    let table = extract_table(target)?;
    Ok(Update {
        table,
        values: Vec::new(),
        where_clauses: Vec::new(),
        returning: Vec::new(),
    })
}

#[pyfunction]
pub fn delete(target: &Bound<'_, PyAny>) -> PyResult<Delete> {
    let table = extract_table(target)?;
    Ok(Delete {
        table,
        where_clauses: Vec::new(),
        returning: Vec::new(),
    })
}

#[allow(dead_code)]
fn _unused_sql_value_anchor(_: SqlValue) {}
