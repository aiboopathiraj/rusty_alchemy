use std::collections::HashSet;
use std::sync::Arc;

use parking_lot::RwLock;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple};

use crate::dialect::get_dialect;
use crate::error::RustyAlchemyError;
use crate::schema::{
    AliasedTable, Column, ColumnCollection, ColumnDef, CteMeta, DataType, Table, TableRef,
};
use crate::sql::compiler::{
    compile_delete_cached_for, compile_insert_cached_for, compile_select_cached,
    compile_select_cached_for, compile_update_cached_for,
};
use crate::sql::{extract_expr_node, extract_expr_with_refs, BinaryOp, ColumnRef, Expr, ExprNode};
use crate::value::SqlValue;

#[derive(Clone, Debug)]
pub enum JoinTarget {
    Table(TableRef),
    Cte(Arc<CteMeta>),
}

impl JoinTarget {
    pub fn effective_name(&self) -> &str {
        match self {
            JoinTarget::Table(tr) => tr.effective_name(),
            JoinTarget::Cte(c) => &c.name,
        }
    }
}

#[derive(Clone, Debug)]
pub struct JoinSpec {
    pub target: JoinTarget,
    pub on_clause: ExprNode,
    pub is_outer: bool,
}

#[pyclass(name = "CTE", module = "rusty_alchemy._core")]
#[derive(Clone, Debug)]
pub struct CTE {
    pub meta: Arc<CteMeta>,
    pub cols: Vec<Column>,
}

#[pymethods]
impl CTE {
    #[getter]
    pub fn name(&self) -> &str {
        &self.meta.name
    }

    #[getter]
    pub fn c(&self) -> ColumnCollection {
        ColumnCollection::new(self.cols.clone())
    }

    #[getter]
    pub fn columns(&self) -> ColumnCollection {
        self.c()
    }

    pub fn __getattr__(&self, name: &str) -> PyResult<Column> {
        self.c().__getattr__(name)
    }

    pub fn __repr__(&self) -> String {
        format!("CTE('{}')", self.meta.name)
    }
}

#[derive(Clone, Debug)]
pub enum OnConflictAction {
    DoNothing,
    DoUpdate {
        set_clauses: Vec<(String, ExprNode)>,
        where_clauses: Vec<ExprNode>,
    },
}

#[derive(Clone, Debug)]
pub struct OnConflictSpec {
    pub index_elements: Vec<String>,
    pub action: OnConflictAction,
}

#[pyclass(name = "Select", module = "rusty_alchemy._core")]
#[derive(Clone)]
pub struct Select {
    pub columns: Vec<ExprNode>,
    pub from_tables: Vec<TableRef>,
    pub referenced_tables: Vec<TableRef>,
    pub from_ctes: Vec<String>,
    pub ctes: Vec<Arc<CteMeta>>,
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
    pub fn push_cte_unique(&mut self, meta: Arc<CteMeta>) {
        if !self.ctes.iter().any(|c| c.name == meta.name) {
            self.ctes.push(meta);
        }
    }

    fn push_refs(&mut self, tables: Vec<TableRef>, ctes: Vec<Arc<CteMeta>>) {
        for tr in tables {
            if !self
                .referenced_tables
                .iter()
                .any(|x| x.effective_name() == tr.effective_name())
            {
                self.referenced_tables.push(tr);
            }
        }
        for c in ctes {
            self.push_cte_unique(c);
        }
    }

    fn known_table_refs(&self) -> Vec<TableRef> {
        let mut out: Vec<TableRef> = if !self.from_tables.is_empty() {
            self.from_tables.clone()
        } else {
            self.referenced_tables.clone()
        };
        for j in &self.joins {
            if let JoinTarget::Table(tr) = &j.target {
                out.push(tr.clone());
            }
        }
        out
    }

    fn infer_join_condition(&self, target: &TableRef) -> PyResult<ExprNode> {
        let existing = self.known_table_refs();
        let mut matches = Vec::new();
        let target_alias = target.effective_name();

        for col in &target.table.inner.columns {
            if let Some(fk) = col.foreign_key() {
                if let Some((ref_table, ref_col)) = fk.target_parts() {
                    for ext in &existing {
                        if ext.table.name() == ref_table {
                            matches.push(ExprNode::Binary {
                                left: Box::new(ExprNode::Column(ColumnRef {
                                    table: Some(target_alias.to_string()),
                                    column: col.name(),
                                })),
                                op: BinaryOp::Eq,
                                right: Box::new(ExprNode::Column(ColumnRef {
                                    table: Some(ext.effective_name().to_string()),
                                    column: ref_col.to_string(),
                                })),
                            });
                        }
                    }
                }
            }
        }

        for ext in &existing {
            for col in &ext.table.inner.columns {
                if let Some(fk) = col.foreign_key() {
                    if let Some((ref_table, ref_col)) = fk.target_parts() {
                        if ref_table == target.table.name() {
                            matches.push(ExprNode::Binary {
                                left: Box::new(ExprNode::Column(ColumnRef {
                                    table: Some(ext.effective_name().to_string()),
                                    column: col.name(),
                                })),
                                op: BinaryOp::Eq,
                                right: Box::new(ExprNode::Column(ColumnRef {
                                    table: Some(target_alias.to_string()),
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
                target.effective_name()
            ))
            .into()),
            _ => Err(RustyAlchemyError::Argument(format!(
                "Ambiguous foreign keys joining table '{}'; pass an explicit onclause",
                target.effective_name()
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
            let (node, tables, ctes) = extract_expr_with_refs(&item)?;
            next.push_refs(tables, ctes);
            next.where_clauses.push(node);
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
        let mut next = self.clone();
        if let Ok(cte_ref) = target.extract::<PyRef<'_, CTE>>() {
            let on_node = match onclause {
                Some(oc) if !oc.is_none() => {
                    let (n, t, c) = extract_expr_with_refs(oc)?;
                    next.push_refs(t, c);
                    n
                }
                _ => {
                    return Err(RustyAlchemyError::Argument(
                        "Joining a CTE requires an explicit onclause".to_string(),
                    )
                    .into());
                }
            };
            next.push_cte_unique(cte_ref.meta.clone());
            next.joins.push(JoinSpec {
                target: JoinTarget::Cte(cte_ref.meta.clone()),
                on_clause: on_node,
                is_outer: isouter,
            });
            return Ok(next);
        }

        let target_ref = extract_table_ref(target)?;
        if next.from_tables.is_empty() {
            let ref_tables = next.referenced_tables.clone();
            for ref_t in ref_tables {
                if ref_t.effective_name() != target_ref.effective_name() {
                    next.from_tables.push(ref_t);
                }
            }
        }
        let on_node = match onclause {
            Some(oc) if !oc.is_none() => {
                let (n, t, c) = extract_expr_with_refs(oc)?;
                next.push_refs(t, c);
                n
            }
            _ => next.infer_join_condition(&target_ref)?,
        };
        next.joins.push(JoinSpec {
            target: JoinTarget::Table(target_ref),
            on_clause: on_node,
            is_outer: isouter,
        });
        Ok(next)
    }

    pub fn select_from(&self, target: &Bound<'_, PyAny>) -> PyResult<Self> {
        let mut next = self.clone();
        if let Ok(cte_ref) = target.extract::<PyRef<'_, CTE>>() {
            next.push_cte_unique(cte_ref.meta.clone());
            if !next.from_ctes.iter().any(|n| n == &cte_ref.meta.name) {
                next.from_ctes.push(cte_ref.meta.name.clone());
            }
            return Ok(next);
        }
        let tr = extract_table_ref(target)?;
        if !next
            .from_tables
            .iter()
            .any(|t| t.effective_name() == tr.effective_name())
        {
            next.from_tables.push(tr);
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
            let (node, tables, ctes) = extract_expr_with_refs(&item)?;
            next.push_refs(tables, ctes);
            next.order_by.push(node);
        }
        Ok(next)
    }

    #[pyo3(signature = (*clauses))]
    pub fn group_by(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in clauses.iter() {
            let (node, tables, ctes) = extract_expr_with_refs(&item)?;
            next.push_refs(tables, ctes);
            next.group_by.push(node);
        }
        Ok(next)
    }

    #[pyo3(signature = (*clauses))]
    pub fn having(&self, clauses: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in clauses.iter() {
            let (node, tables, ctes) = extract_expr_with_refs(&item)?;
            next.push_refs(tables, ctes);
            next.having.push(node);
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
            } else if let Ok(opt_list) = rel.getattr("_ra_option_strings") {
                for item in opt_list.try_iter()? {
                    next.includes.push(item?.extract::<String>()?);
                }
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
            } else if let Ok(opt_list) = opt.getattr("_ra_option_strings") {
                for item in opt_list.try_iter()? {
                    next.includes.push(item?.extract::<String>()?);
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

    pub fn cte(&self, name: &str) -> PyResult<CTE> {
        let compiled = compile_select_cached(self, None)?;
        let mut ast_sel = self.clone();
        ast_sel.orm_model = None;
        let meta = Arc::new(CteMeta {
            name: name.to_string(),
            sql: compiled.sql,
            params: compiled.params,
            ast: Some(Box::new(ast_sel)),
        });
        let mut cols = Vec::with_capacity(self.columns.len());
        for (idx, expr) in self.columns.iter().enumerate() {
            let col_name = match expr {
                ExprNode::Column(c) => c.column.clone(),
                ExprNode::Alias { alias, .. } => alias.clone(),
                _ => format!("col_{idx}"),
            };
            cols.push(Column {
                def: Arc::new(RwLock::new(ColumnDef {
                    name: col_name,
                    data_type: DataType::Text,
                    primary_key: false,
                    autoincrement: false,
                    nullable: true,
                    unique: false,
                    index: false,
                    default: None,
                    server_default: None,
                    foreign_key: None,
                    table_name: Some(name.to_string()),
                    table_def: None,
                    alias_of: None,
                    cte_meta: Some(meta.clone()),
                })),
            });
        }
        Ok(CTE { meta, cols })
    }

    #[pyo3(signature = (*ctes))]
    pub fn with_cte(&self, ctes: &Bound<'_, PyTuple>) -> PyResult<Self> {
        let mut next = self.clone();
        for item in ctes.iter() {
            let cte_ref = item.extract::<PyRef<'_, CTE>>()?;
            next.push_cte_unique(cte_ref.meta.clone());
        }
        Ok(next)
    }

    #[getter]
    pub fn _orm_model(&self, py: Python<'_>) -> Option<Py<PyAny>> {
        self.orm_model.as_ref().map(|m| m.clone_ref(py))
    }

    #[getter]
    pub fn _includes(&self) -> Vec<String> {
        self.includes.clone()
    }

    pub fn _with_orm_model(&self, model: Option<Py<PyAny>>) -> Self {
        let mut next = self.clone();
        next.orm_model = model.map(Arc::new);
        next
    }

    pub fn _with_joined_relation(
        &self,
        target: &Bound<'_, PyAny>,
        onclause: &Bound<'_, PyAny>,
        prefix: &str,
    ) -> PyResult<Self> {
        let mut next = self.join(target, Some(onclause), true)?;
        next.orm_model = None;
        next.includes.clear();
        let tr = extract_table_ref(target)?;
        let alias = tr.effective_name().to_string();
        for col in &tr.table.inner.columns {
            let col_name = col.name();
            next.columns.push(ExprNode::Alias {
                expr: Box::new(ExprNode::Column(ColumnRef {
                    table: Some(alias.clone()),
                    column: col_name.clone(),
                })),
                alias: format!("{prefix}{col_name}"),
            });
        }
        Ok(next)
    }

    #[pyo3(signature = (dialect=None))]
    pub fn compile(
        &self,
        py: Python<'_>,
        dialect: Option<&str>,
    ) -> PyResult<(String, Vec<Py<PyAny>>)> {
        let dia = get_dialect(dialect)?;
        let compiled = compile_select_cached_for(self, None, dia)?;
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
    pub on_conflict: Option<OnConflictSpec>,
}

#[pymethods]
impl Insert {
    #[getter]
    pub fn excluded(&self) -> ColumnCollection {
        let cols = self
            .table
            .inner
            .columns
            .iter()
            .map(|c| Column::new_detached(c.name(), Some("excluded".to_string())))
            .collect();
        ColumnCollection::new(cols)
    }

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

    #[pyo3(signature = (*, index_elements=None))]
    pub fn on_conflict_do_nothing(
        &self,
        index_elements: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Self> {
        let elems = extract_index_elements(index_elements)?;
        let mut next = self.clone();
        next.on_conflict = Some(OnConflictSpec {
            index_elements: elems,
            action: OnConflictAction::DoNothing,
        });
        Ok(next)
    }

    #[pyo3(signature = (*, index_elements=None, set_=None, where_=None, **kwargs))]
    pub fn on_conflict_do_update(
        &self,
        index_elements: Option<&Bound<'_, PyAny>>,
        set_: Option<&Bound<'_, PyDict>>,
        where_: Option<&Bound<'_, PyAny>>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Self> {
        let elems = extract_index_elements(index_elements)?;
        if elems.is_empty() {
            return Err(RustyAlchemyError::Argument(
                "on_conflict_do_update requires non-empty index_elements".to_string(),
            )
            .into());
        }
        let set_clauses = extract_value_pairs(set_, kwargs)?;
        if set_clauses.is_empty() {
            return Err(RustyAlchemyError::Argument(
                "on_conflict_do_update requires set_ mapping or keyword arguments".to_string(),
            )
            .into());
        }
        let mut where_clauses = Vec::new();
        if let Some(w) = where_ {
            if !w.is_none() {
                where_clauses.push(extract_expr_node(w)?);
            }
        }
        let mut next = self.clone();
        next.on_conflict = Some(OnConflictSpec {
            index_elements: elems,
            action: OnConflictAction::DoUpdate {
                set_clauses,
                where_clauses,
            },
        });
        Ok(next)
    }

    #[pyo3(signature = (set_=None, **kwargs))]
    pub fn on_duplicate_key_update(
        &self,
        set_: Option<&Bound<'_, PyDict>>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Self> {
        let set_clauses = extract_value_pairs(set_, kwargs)?;
        if set_clauses.is_empty() {
            return Err(RustyAlchemyError::Argument(
                "on_duplicate_key_update requires set_ mapping or keyword arguments".to_string(),
            )
            .into());
        }
        let mut next = self.clone();
        next.on_conflict = Some(OnConflictSpec {
            index_elements: Vec::new(),
            action: OnConflictAction::DoUpdate {
                set_clauses,
                where_clauses: Vec::new(),
            },
        });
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

    #[pyo3(signature = (dialect=None))]
    pub fn compile(
        &self,
        py: Python<'_>,
        dialect: Option<&str>,
    ) -> PyResult<(String, Vec<Py<PyAny>>)> {
        let dia = get_dialect(dialect)?;
        let compiled = compile_insert_cached_for(self, None, dia)?;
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

    #[pyo3(signature = (dialect=None))]
    pub fn compile(
        &self,
        py: Python<'_>,
        dialect: Option<&str>,
    ) -> PyResult<(String, Vec<Py<PyAny>>)> {
        let dia = get_dialect(dialect)?;
        let compiled = compile_update_cached_for(self, None, dia)?;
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

    #[pyo3(signature = (dialect=None))]
    pub fn compile(
        &self,
        py: Python<'_>,
        dialect: Option<&str>,
    ) -> PyResult<(String, Vec<Py<PyAny>>)> {
        let dia = get_dialect(dialect)?;
        let compiled = compile_delete_cached_for(self, None, dia)?;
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
    if let Ok(aliased) = obj.extract::<PyRef<'_, AliasedTable>>() {
        return Ok(aliased.table.clone());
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

pub fn extract_table_ref(obj: &Bound<'_, PyAny>) -> PyResult<TableRef> {
    if let Ok(aliased) = obj.extract::<PyRef<'_, AliasedTable>>() {
        return Ok(TableRef {
            table: aliased.table.clone(),
            alias: Some(aliased.alias.clone()),
        });
    }
    if let Ok(aliased_attr) = obj.getattr("_aliased_table") {
        if let Ok(aliased) = aliased_attr.extract::<PyRef<'_, AliasedTable>>() {
            return Ok(TableRef {
                table: aliased.table.clone(),
                alias: Some(aliased.alias.clone()),
            });
        }
    }
    let table = extract_table(obj)?;
    Ok(TableRef { table, alias: None })
}

fn extract_index_elements(obj: Option<&Bound<'_, PyAny>>) -> PyResult<Vec<String>> {
    let Some(val) = obj else {
        return Ok(Vec::new());
    };
    if val.is_none() {
        return Ok(Vec::new());
    }
    let mut out = Vec::new();
    for item in val.try_iter()? {
        let item = item?;
        if let Ok(s) = item.extract::<String>() {
            out.push(s);
        } else if let Ok(col) = item.extract::<PyRef<'_, Column>>() {
            out.push(col.name());
        } else if let Ok(inner) = item.getattr("_column") {
            if let Ok(col) = inner.extract::<PyRef<'_, Column>>() {
                out.push(col.name());
            }
        } else {
            return Err(RustyAlchemyError::Argument(format!(
                "Invalid index_elements entry: {}",
                item.repr()?
            ))
            .into());
        }
    }
    Ok(out)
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
    let mut from_ctes = Vec::new();
    let mut ctes: Vec<Arc<CteMeta>> = Vec::new();
    let mut seen_tables = HashSet::new();
    let mut seen_refs = HashSet::new();
    let mut seen_ctes = HashSet::new();
    let mut orm_model: Option<Arc<Py<PyAny>>> = None;
    let mut single_model_candidate = entities.len() == 1;

    for item in entities.iter() {
        if let Ok(cte_ref) = item.extract::<PyRef<'_, CTE>>() {
            single_model_candidate = false;
            if seen_ctes.insert(cte_ref.meta.name.clone()) {
                ctes.push(cte_ref.meta.clone());
            }
            if !from_ctes.iter().any(|n| n == &cte_ref.meta.name) {
                from_ctes.push(cte_ref.meta.name.clone());
            }
            for col in &cte_ref.cols {
                columns.push(col.to_expr().node);
            }
            continue;
        }
        if let Ok(aliased) = item.extract::<PyRef<'_, AliasedTable>>() {
            single_model_candidate = false;
            if seen_tables.insert(aliased.alias.clone()) {
                from_tables.push(TableRef {
                    table: aliased.table.clone(),
                    alias: Some(aliased.alias.clone()),
                });
            }
            for col in &aliased.c().keys() {
                columns.push(ExprNode::Column(ColumnRef {
                    table: Some(aliased.alias.clone()),
                    column: col.clone(),
                }));
            }
            continue;
        }
        if let Ok(aliased_attr) = item.getattr("_aliased_table") {
            if let Ok(aliased) = aliased_attr.extract::<PyRef<'_, AliasedTable>>() {
                if single_model_candidate && orm_model.is_none() {
                    if let Ok(model_cls) = item.getattr("_model_cls") {
                        orm_model = Some(Arc::new(model_cls.unbind()));
                    } else {
                        single_model_candidate = false;
                    }
                } else {
                    single_model_candidate = false;
                }
                if seen_tables.insert(aliased.alias.clone()) {
                    from_tables.push(TableRef {
                        table: aliased.table.clone(),
                        alias: Some(aliased.alias.clone()),
                    });
                }
                for col in &aliased.c().keys() {
                    columns.push(ExprNode::Column(ColumnRef {
                        table: Some(aliased.alias.clone()),
                        column: col.clone(),
                    }));
                }
                continue;
            }
        }
        if let Ok(table) = item.extract::<PyRef<'_, Table>>() {
            single_model_candidate = false;
            if seen_tables.insert(table.name().to_string()) {
                from_tables.push(TableRef {
                    table: table.clone(),
                    alias: None,
                });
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
                    from_tables.push(TableRef {
                        table: table.clone(),
                        alias: None,
                    });
                }
                for col in &table.inner.columns {
                    columns.push(col.to_expr().node);
                }
                continue;
            }
        }
        single_model_candidate = false;
        let (expr_node, expr_tables, expr_ctes) = extract_expr_with_refs(&item)?;
        for tr in expr_tables {
            if seen_refs.insert(tr.effective_name().to_string()) {
                referenced_tables.push(tr);
            }
        }
        for c in expr_ctes {
            if seen_ctes.insert(c.name.clone()) {
                ctes.push(c);
            }
        }
        columns.push(expr_node);
    }

    let _ = py;
    Ok(Select {
        columns,
        from_tables,
        referenced_tables,
        from_ctes,
        ctes,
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
#[pyo3(signature = (target, name=None))]
pub fn aliased_table(target: &Bound<'_, PyAny>, name: Option<String>) -> PyResult<AliasedTable> {
    let table = extract_table(target)?;
    Ok(AliasedTable::from_table(table, name))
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
        on_conflict: None,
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
