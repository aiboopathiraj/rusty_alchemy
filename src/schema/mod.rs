pub mod ddl;

use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Weak};

use parking_lot::RwLock;
use pyo3::exceptions::{PyAttributeError, PyKeyError};
use pyo3::prelude::*;

use crate::engine::{Connection, Engine};
use crate::error::RustyAlchemyError;
use crate::sql::{ColumnRef, Expr, ExprNode};
use crate::value::SqlValue;

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum DataType {
    Integer,
    SmallInteger,
    BigInteger,
    String(Option<usize>),
    Text,
    Float,
    Numeric,
    Boolean,
    DateTime,
    Date,
    Uuid,
    Json,
    Blob,
}

impl DataType {
    pub fn to_sqlite_sql(&self) -> &'static str {
        match self {
            DataType::Integer
            | DataType::SmallInteger
            | DataType::BigInteger
            | DataType::Boolean => "INTEGER",
            DataType::Float | DataType::Numeric => "REAL",
            DataType::String(_)
            | DataType::Text
            | DataType::DateTime
            | DataType::Date
            | DataType::Uuid
            | DataType::Json => "TEXT",
            DataType::Blob => "BLOB",
        }
    }

    pub fn from_name(name: &str, length: Option<usize>) -> Option<Self> {
        match name.to_ascii_lowercase().as_str() {
            "integer" | "int" => Some(DataType::Integer),
            "smallinteger" | "smallint" => Some(DataType::SmallInteger),
            "biginteger" | "bigint" => Some(DataType::BigInteger),
            "string" | "varchar" | "str" => Some(DataType::String(length)),
            "text" => Some(DataType::Text),
            "float" | "real" | "double" => Some(DataType::Float),
            "numeric" | "decimal" => Some(DataType::Numeric),
            "boolean" | "bool" => Some(DataType::Boolean),
            "datetime" | "timestamp" => Some(DataType::DateTime),
            "date" => Some(DataType::Date),
            "uuid" => Some(DataType::Uuid),
            "json" => Some(DataType::Json),
            "blob" | "largebinary" | "bytes" => Some(DataType::Blob),
            _ => None,
        }
    }
}

#[pyclass(name = "SqlType", module = "rusty_alchemy._core")]
#[derive(Clone, Debug)]
pub struct PySqlType {
    pub kind: DataType,
}

#[pymethods]
impl PySqlType {
    #[new]
    #[pyo3(signature = (name, length=None))]
    pub fn new(name: &str, length: Option<usize>) -> PyResult<Self> {
        let kind = DataType::from_name(name, length).ok_or_else(|| {
            RustyAlchemyError::Argument(format!("Unknown SQL column type: '{name}'"))
        })?;
        Ok(Self { kind })
    }

    #[getter]
    pub fn name(&self) -> &'static str {
        match self.kind {
            DataType::Integer => "Integer",
            DataType::SmallInteger => "SmallInteger",
            DataType::BigInteger => "BigInteger",
            DataType::String(_) => "String",
            DataType::Text => "Text",
            DataType::Float => "Float",
            DataType::Numeric => "Numeric",
            DataType::Boolean => "Boolean",
            DataType::DateTime => "DateTime",
            DataType::Date => "Date",
            DataType::Uuid => "Uuid",
            DataType::Json => "JSON",
            DataType::Blob => "LargeBinary",
        }
    }

    pub fn __repr__(&self) -> String {
        match &self.kind {
            DataType::String(Some(len)) => format!("String({len})"),
            _ => format!("{}()", self.name()),
        }
    }
}

#[pyclass(name = "ForeignKey", module = "rusty_alchemy._core")]
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ForeignKey {
    #[pyo3(get)]
    pub target: String,
    #[pyo3(get)]
    pub ondelete: Option<String>,
    #[pyo3(get)]
    pub onupdate: Option<String>,
}

impl ForeignKey {
    pub fn target_parts(&self) -> Option<(&str, &str)> {
        self.target.split_once('.')
    }
}

#[pymethods]
impl ForeignKey {
    #[new]
    #[pyo3(signature = (target, *, ondelete=None, onupdate=None))]
    pub fn new(target: &str, ondelete: Option<String>, onupdate: Option<String>) -> PyResult<Self> {
        if !target.contains('.') {
            return Err(RustyAlchemyError::Argument(format!(
                "ForeignKey target '{target}' must be in 'table.column' format"
            ))
            .into());
        }
        Ok(Self {
            target: target.to_string(),
            ondelete,
            onupdate,
        })
    }

    pub fn __repr__(&self) -> String {
        format!("ForeignKey('{}')", self.target)
    }
}

#[derive(Clone)]
pub struct CteMeta {
    pub name: String,
    pub sql: String,
    pub params: Vec<SqlValue>,
    pub ast: Option<Box<crate::sql::stmt::Select>>,
}

impl std::fmt::Debug for CteMeta {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("CteMeta")
            .field("name", &self.name)
            .field("sql", &self.sql)
            .finish()
    }
}

#[derive(Clone, Debug)]
pub struct TableRef {
    pub table: Table,
    pub alias: Option<String>,
}

impl TableRef {
    pub fn effective_name(&self) -> &str {
        self.alias.as_deref().unwrap_or_else(|| self.table.name())
    }
}

#[derive(Clone, Debug)]
pub struct ColumnDef {
    pub name: String,
    pub data_type: DataType,
    pub primary_key: bool,
    pub autoincrement: bool,
    pub nullable: bool,
    pub unique: bool,
    pub index: bool,
    pub default: Option<SqlValue>,
    pub server_default: Option<String>,
    pub foreign_key: Option<ForeignKey>,
    pub table_name: Option<String>,
    pub table_def: Option<Weak<TableDef>>,
    pub alias_of: Option<Table>,
    pub cte_meta: Option<Arc<CteMeta>>,
}

#[pyclass(name = "Column", module = "rusty_alchemy._core")]
#[derive(Clone, Debug)]
pub struct Column {
    pub def: Arc<RwLock<ColumnDef>>,
}

impl Column {
    pub fn new_detached(name: String, table_name: Option<String>) -> Self {
        Self {
            def: Arc::new(RwLock::new(ColumnDef {
                name,
                data_type: DataType::Text,
                primary_key: false,
                autoincrement: false,
                nullable: true,
                unique: false,
                index: false,
                default: None,
                server_default: None,
                foreign_key: None,
                table_name,
                table_def: None,
                alias_of: None,
                cte_meta: None,
            })),
        }
    }

    pub fn def_clone(&self) -> ColumnDef {
        self.def.read().clone()
    }

    pub fn bind_table(&self, table_name: &str, table_def: Weak<TableDef>) {
        let mut guard = self.def.write();
        guard.table_name = Some(table_name.to_string());
        guard.table_def = Some(table_def);
    }

    pub fn parent_table(&self) -> Option<Table> {
        let guard = self.def.read();
        if let Some(tbl) = &guard.alias_of {
            return Some(tbl.clone());
        }
        guard
            .table_def
            .as_ref()
            .and_then(|w| w.upgrade())
            .map(|inner| Table { inner })
    }

    pub fn to_expr(&self) -> Expr {
        let def = self.def.read();
        let tables = if let Some(tbl) = &def.alias_of {
            vec![TableRef {
                table: tbl.clone(),
                alias: def.table_name.clone(),
            }]
        } else if let Some(inner) = def.table_def.as_ref().and_then(|w| w.upgrade()) {
            vec![TableRef {
                table: Table { inner },
                alias: None,
            }]
        } else {
            Vec::new()
        };
        let ctes = def
            .cte_meta
            .as_ref()
            .map(|c| vec![c.clone()])
            .unwrap_or_default();
        Expr::with_refs(
            ExprNode::Column(ColumnRef {
                table: def.table_name.clone(),
                column: def.name.clone(),
            }),
            tables,
            ctes,
        )
    }
}

pub fn extract_data_type(obj: &Bound<'_, PyAny>) -> PyResult<DataType> {
    if let Ok(st) = obj.extract::<PyRef<'_, PySqlType>>() {
        return Ok(st.kind.clone());
    }
    if let Ok(inner) = obj.getattr("_rust_type") {
        if let Ok(st) = inner.extract::<PyRef<'_, PySqlType>>() {
            return Ok(st.kind.clone());
        }
    }
    if let Ok(type_name) = obj.getattr("__name__") {
        if let Ok(name) = type_name.extract::<String>() {
            if let Some(dt) = DataType::from_name(&name, None) {
                return Ok(dt);
            }
        }
    }
    if let Ok(name) = obj.extract::<String>() {
        if let Some(dt) = DataType::from_name(&name, None) {
            return Ok(dt);
        }
    }
    Err(RustyAlchemyError::Argument(format!("Invalid column type: {}", obj.repr()?)).into())
}

#[pymethods]
impl Column {
    #[new]
    #[pyo3(signature = (
        name,
        col_type,
        *args,
        primary_key=false,
        autoincrement=true,
        nullable=None,
        unique=false,
        index=false,
        default=None,
        server_default=None,
        foreign_key=None
    ))]
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        name: &str,
        col_type: &Bound<'_, PyAny>,
        args: &Bound<'_, pyo3::types::PyTuple>,
        primary_key: bool,
        autoincrement: bool,
        nullable: Option<bool>,
        unique: bool,
        index: bool,
        default: Option<&Bound<'_, PyAny>>,
        server_default: Option<String>,
        foreign_key: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Self> {
        let data_type = extract_data_type(col_type)?;
        let mut fk_spec = match foreign_key {
            Some(fk) if !fk.is_none() => {
                if let Ok(fk_ref) = fk.extract::<PyRef<'_, ForeignKey>>() {
                    Some(fk_ref.clone())
                } else if let Ok(target) = fk.extract::<String>() {
                    Some(ForeignKey::new(&target, None, None)?)
                } else {
                    return Err(RustyAlchemyError::Argument(
                        "foreign_key must be a ForeignKey or 'table.column' string".to_string(),
                    )
                    .into());
                }
            }
            _ => None,
        };

        for arg in args.iter() {
            if let Ok(fk_ref) = arg.extract::<PyRef<'_, ForeignKey>>() {
                fk_spec = Some(fk_ref.clone());
            } else {
                return Err(RustyAlchemyError::Argument(format!(
                    "Unsupported positional Column argument: {}",
                    arg.repr()?
                ))
                .into());
            }
        }

        let default_val = match default {
            Some(d) if !d.is_none() && !d.is_callable() => Some(SqlValue::from_py(d)?),
            _ => None,
        };
        let is_nullable = nullable.unwrap_or(!primary_key);

        Ok(Self {
            def: Arc::new(RwLock::new(ColumnDef {
                name: name.to_string(),
                data_type,
                primary_key,
                autoincrement,
                nullable: is_nullable,
                unique,
                index,
                default: default_val,
                server_default,
                foreign_key: fk_spec,
                table_name: None,
                table_def: None,
                alias_of: None,
                cte_meta: None,
            })),
        })
    }

    #[getter]
    pub fn name(&self) -> String {
        self.def.read().name.clone()
    }

    #[getter]
    pub fn table_name(&self) -> Option<String> {
        self.def.read().table_name.clone()
    }

    #[getter]
    pub fn primary_key(&self) -> bool {
        self.def.read().primary_key
    }

    #[getter]
    pub fn autoincrement(&self) -> bool {
        self.def.read().autoincrement
    }

    #[getter]
    pub fn nullable(&self) -> bool {
        self.def.read().nullable
    }

    #[getter]
    pub fn unique(&self) -> bool {
        self.def.read().unique
    }

    #[getter]
    pub fn index(&self) -> bool {
        self.def.read().index
    }

    #[getter]
    pub fn sql_type(&self) -> String {
        self.def.read().data_type.to_sqlite_sql().to_string()
    }

    #[getter]
    pub fn server_default(&self) -> Option<String> {
        self.def.read().server_default.clone()
    }

    #[getter]
    pub fn default(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        match &self.def.read().default {
            Some(v) => v.to_py(py),
            None => Ok(py.None()),
        }
    }

    #[getter]
    pub fn foreign_key(&self) -> Option<ForeignKey> {
        self.def.read().foreign_key.clone()
    }

    #[pyo3(signature = (single_pk=false, single_pk_auto=false, dialect=None))]
    pub fn ddl_clause(
        &self,
        single_pk: bool,
        single_pk_auto: bool,
        dialect: Option<&str>,
    ) -> PyResult<String> {
        let d = self.def.read();
        let dia = crate::dialect::get_dialect(dialect)?;
        Ok(ddl::compile_column_definition(
            dia,
            &d,
            single_pk,
            single_pk_auto,
        ))
    }

    pub fn __eq__(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().__eq__(other)
    }

    pub fn __ne__(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().__ne__(other)
    }

    pub fn __lt__(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().__lt__(other)
    }

    pub fn __le__(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().__le__(other)
    }

    pub fn __gt__(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().__gt__(other)
    }

    pub fn __ge__(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().__ge__(other)
    }

    pub fn __add__(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().__add__(other)
    }

    pub fn __sub__(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().__sub__(other)
    }

    pub fn __mul__(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().__mul__(other)
    }

    pub fn __truediv__(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().__truediv__(other)
    }

    pub fn __invert__(&self) -> Expr {
        self.to_expr().__invert__()
    }

    pub fn __bool__(&self) -> PyResult<bool> {
        Err(pyo3::exceptions::PyTypeError::new_err(
            "Boolean value of Column expression is not defined",
        ))
    }

    pub fn __hash__(&self) -> isize {
        Arc::as_ptr(&self.def) as isize
    }

    pub fn in_(&self, items: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().in_(items)
    }

    pub fn not_in(&self, items: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().not_in(items)
    }

    pub fn like(&self, pattern: &str) -> Expr {
        self.to_expr().like(pattern)
    }

    pub fn not_like(&self, pattern: &str) -> Expr {
        self.to_expr().not_like(pattern)
    }

    pub fn ilike(&self, pattern: &str) -> Expr {
        self.to_expr().ilike(pattern)
    }

    pub fn contains(&self, substring: &str) -> Expr {
        self.to_expr().contains(substring)
    }

    pub fn startswith(&self, prefix: &str) -> Expr {
        self.to_expr().startswith(prefix)
    }

    pub fn endswith(&self, suffix: &str) -> Expr {
        self.to_expr().endswith(suffix)
    }

    pub fn is_(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().is_(other)
    }

    pub fn is_not(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().is_not(other)
    }

    pub fn between(&self, low: &Bound<'_, PyAny>, high: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().between(low, high)
    }

    pub fn asc(&self) -> Expr {
        self.to_expr().asc()
    }

    pub fn desc(&self) -> Expr {
        self.to_expr().desc()
    }

    pub fn label(&self, alias: &str) -> Expr {
        self.to_expr().label(alias)
    }

    pub fn concat(&self, other: &Bound<'_, PyAny>) -> PyResult<Expr> {
        self.to_expr().concat(other)
    }

    pub fn distinct(&self) -> Expr {
        let e = self.to_expr();
        Expr::with_refs(
            crate::sql::ExprNode::Distinct(Box::new(e.node)),
            e.tables,
            e.ctes,
        )
    }

    #[pyo3(signature = (partition_by=None, order_by=None))]
    pub fn over(
        &self,
        partition_by: Option<&Bound<'_, PyAny>>,
        order_by: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Expr> {
        self.to_expr().over(partition_by, order_by)
    }

    pub fn __repr__(&self) -> String {
        let d = self.def.read();
        match &d.table_name {
            Some(t) => format!("Column('{t}.{}')", d.name),
            None => format!("Column('{}')", d.name),
        }
    }
}

#[pyclass(name = "ColumnCollection", module = "rusty_alchemy._core")]
#[derive(Clone)]
pub struct ColumnCollection {
    cols: Vec<Column>,
}

impl ColumnCollection {
    pub fn new(cols: Vec<Column>) -> Self {
        Self { cols }
    }
}

#[pymethods]
impl ColumnCollection {
    pub fn __getattr__(&self, name: &str) -> PyResult<Column> {
        self.cols
            .iter()
            .find(|c| c.name() == name)
            .cloned()
            .ok_or_else(|| PyAttributeError::new_err(format!("No column named '{name}'")))
    }

    pub fn __getitem__(&self, name: &str) -> PyResult<Column> {
        self.cols
            .iter()
            .find(|c| c.name() == name)
            .cloned()
            .ok_or_else(|| PyKeyError::new_err(format!("No column named '{name}'")))
    }

    pub fn __len__(&self) -> usize {
        self.cols.len()
    }

    pub fn __iter__(&self) -> ColumnCollectionIter {
        ColumnCollectionIter {
            cols: self.cols.clone(),
            pos: 0,
        }
    }

    pub fn keys(&self) -> Vec<String> {
        self.cols.iter().map(|c| c.name()).collect()
    }
}

#[pyclass(module = "rusty_alchemy._core")]
pub struct ColumnCollectionIter {
    cols: Vec<Column>,
    pos: usize,
}

#[pymethods]
impl ColumnCollectionIter {
    pub fn __iter__(slf: PyRef<'_, Self>) -> PyRef<'_, Self> {
        slf
    }

    pub fn __next__(&mut self) -> Option<Column> {
        if self.pos >= self.cols.len() {
            return None;
        }
        let col = self.cols[self.pos].clone();
        self.pos += 1;
        Some(col)
    }
}

#[derive(Clone, Debug)]
pub struct TableDef {
    pub name: String,
    pub columns: Vec<Column>,
    pub indexes: Vec<Index>,
}

#[pyclass(name = "Table", module = "rusty_alchemy._core")]
#[derive(Clone, Debug)]
pub struct Table {
    pub inner: Arc<TableDef>,
}

impl Table {
    pub fn column_defs(&self) -> Vec<ColumnDef> {
        self.inner.columns.iter().map(|c| c.def_clone()).collect()
    }

    pub fn primary_key_columns(&self) -> Vec<Column> {
        self.inner
            .columns
            .iter()
            .filter(|c| c.primary_key())
            .cloned()
            .collect()
    }
}

#[pymethods]
impl Table {
    #[new]
    #[pyo3(signature = (name, metadata, *columns, autoload_with=None))]
    pub fn new(
        py: Python<'_>,
        name: &str,
        metadata: Option<&Bound<'_, PyAny>>,
        columns: &Bound<'_, pyo3::types::PyTuple>,
        autoload_with: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Self> {
        if let Some(bind) = autoload_with {
            if !bind.is_none() {
                let schema_mod = py.import("rusty_alchemy.schema")?;
                let helper = schema_mod.getattr("_reflect_single_table")?;
                let md_arg = match metadata {
                    Some(m) => m.as_any().clone(),
                    None => py.None().into_bound(py),
                };
                let tbl_obj = helper.call1((name, md_arg, bind))?;
                return Ok(tbl_obj.extract::<PyRef<'_, Table>>()?.clone());
            }
        }
        let mut cols = Vec::with_capacity(columns.len());
        let mut indexes = Vec::new();
        let mut seen = HashSet::new();
        for item in columns.iter() {
            if let Ok(idx) = item.extract::<PyRef<'_, Index>>() {
                indexes.push(idx.clone());
                continue;
            }
            let col = item.extract::<PyRef<'_, Column>>()?.clone();
            let col_name = col.name();
            if !seen.insert(col_name.clone()) {
                return Err(RustyAlchemyError::Argument(format!(
                    "Duplicate column '{col_name}' in table '{name}'"
                ))
                .into());
            }
            cols.push(col);
        }

        let inner = Arc::new(TableDef {
            name: name.to_string(),
            columns: cols,
            indexes,
        });
        for col in &inner.columns {
            col.bind_table(name, Arc::downgrade(&inner));
        }
        let table = Self { inner };

        if let Some(md_obj) = metadata {
            if !md_obj.is_none() {
                let md = md_obj.extract::<PyRef<'_, MetaData>>()?;
                md.register_table(table.clone())?;
            }
        }
        Ok(table)
    }

    #[getter]
    pub fn name(&self) -> &str {
        &self.inner.name
    }

    #[getter]
    pub fn c(&self) -> ColumnCollection {
        ColumnCollection {
            cols: self.inner.columns.clone(),
        }
    }

    #[getter]
    pub fn columns(&self) -> ColumnCollection {
        self.c()
    }

    #[pyo3(signature = (bind, *, checkfirst=true))]
    pub fn create(
        &self,
        py: Python<'_>,
        bind: &Bound<'_, PyAny>,
        checkfirst: bool,
    ) -> PyResult<()> {
        let dia = bind_dialect(bind)?;
        let stmts = ddl::compile_create_table_for(self, checkfirst, dia);
        exec_ddl_statements(py, bind, &stmts)
    }

    #[pyo3(signature = (bind, *, checkfirst=true))]
    pub fn drop(&self, py: Python<'_>, bind: &Bound<'_, PyAny>, checkfirst: bool) -> PyResult<()> {
        let dia = bind_dialect(bind)?;
        let stmt = ddl::compile_drop_table_for(self, checkfirst, dia);
        exec_ddl_statements(py, bind, &[stmt])
    }

    #[pyo3(signature = (checkfirst=true, dialect=None))]
    pub fn create_sql(&self, checkfirst: bool, dialect: Option<&str>) -> PyResult<Vec<String>> {
        let dia = crate::dialect::get_dialect(dialect)?;
        Ok(ddl::compile_create_table_for(self, checkfirst, dia))
    }

    pub fn __repr__(&self) -> String {
        let names: Vec<String> = self.inner.columns.iter().map(|c| c.name()).collect();
        format!("Table('{}', [{}])", self.inner.name, names.join(", "))
    }
}

#[pyclass(name = "AliasedTable", module = "rusty_alchemy._core")]
#[derive(Clone, Debug)]
pub struct AliasedTable {
    pub table: Table,
    #[pyo3(get)]
    pub alias: String,
}

impl AliasedTable {
    pub fn from_table(table: Table, alias: Option<String>) -> Self {
        let resolved_alias = alias.unwrap_or_else(|| format!("{}_1", table.name()));
        Self {
            table,
            alias: resolved_alias,
        }
    }
}

#[pymethods]
impl AliasedTable {
    #[new]
    #[pyo3(signature = (table, alias=None))]
    pub fn new(table: PyRef<'_, Table>, alias: Option<String>) -> Self {
        Self::from_table((*table).clone(), alias)
    }

    #[getter]
    pub fn name(&self) -> &str {
        &self.alias
    }

    #[getter]
    pub fn table_name(&self) -> &str {
        self.table.name()
    }

    #[getter]
    pub fn c(&self) -> ColumnCollection {
        let aliased_cols = self
            .table
            .inner
            .columns
            .iter()
            .map(|c| {
                let mut def = c.def_clone();
                def.table_name = Some(self.alias.clone());
                def.table_def = None;
                def.alias_of = Some(self.table.clone());
                Column {
                    def: Arc::new(RwLock::new(def)),
                }
            })
            .collect();
        ColumnCollection::new(aliased_cols)
    }

    #[getter]
    pub fn columns(&self) -> ColumnCollection {
        self.c()
    }

    pub fn __getattr__(&self, name: &str) -> PyResult<Column> {
        self.c().__getattr__(name)
    }

    pub fn __repr__(&self) -> String {
        format!("AliasedTable('{}' AS '{}')", self.table.name(), self.alias)
    }
}

#[pyclass(name = "Index", module = "rusty_alchemy._core")]
#[derive(Clone, Debug)]
pub struct Index {
    #[pyo3(get)]
    pub name: String,
    pub columns: Vec<Column>,
    #[pyo3(get)]
    pub unique: bool,
}

#[pymethods]
impl Index {
    #[new]
    #[pyo3(signature = (name, *columns, unique=false))]
    pub fn new(
        name: &str,
        columns: &Bound<'_, pyo3::types::PyTuple>,
        unique: bool,
    ) -> PyResult<Self> {
        let mut cols = Vec::with_capacity(columns.len());
        for item in columns.iter() {
            let col = item.extract::<PyRef<'_, Column>>()?.clone();
            cols.push(col);
        }
        if cols.is_empty() {
            return Err(RustyAlchemyError::Argument(
                "Index requires at least one Column".to_string(),
            )
            .into());
        }
        Ok(Self {
            name: name.to_string(),
            columns: cols,
            unique,
        })
    }

    #[pyo3(signature = (bind, *, checkfirst=true))]
    pub fn create(
        &self,
        py: Python<'_>,
        bind: &Bound<'_, PyAny>,
        checkfirst: bool,
    ) -> PyResult<()> {
        let dia = bind_dialect(bind)?;
        let sql = ddl::compile_create_index_for(self, checkfirst, dia)?;
        exec_ddl_statements(py, bind, &[sql])
    }

    #[pyo3(signature = (bind, *, checkfirst=true))]
    pub fn drop(&self, py: Python<'_>, bind: &Bound<'_, PyAny>, checkfirst: bool) -> PyResult<()> {
        let dia = bind_dialect(bind)?;
        let sql = ddl::compile_drop_index_for(self, checkfirst, dia);
        exec_ddl_statements(py, bind, &[sql])
    }

    pub fn __repr__(&self) -> String {
        format!("Index('{}', unique={})", self.name, self.unique)
    }
}

#[pyclass(name = "MetaData", module = "rusty_alchemy._core")]
#[derive(Clone, Default)]
pub struct MetaData {
    tables: Arc<RwLock<Vec<Table>>>,
}

impl MetaData {
    pub fn register_table(&self, table: Table) -> PyResult<()> {
        let mut guard = self.tables.write();
        if let Some(pos) = guard.iter().position(|t| t.name() == table.name()) {
            guard[pos] = table;
        } else {
            guard.push(table);
        }
        Ok(())
    }

    pub fn sorted_tables(&self) -> Vec<Table> {
        let guard = self.tables.read();
        topo_sort_tables(&guard)
    }
}

#[pymethods]
impl MetaData {
    #[new]
    pub fn new() -> Self {
        Self::default()
    }

    #[getter]
    pub fn tables(&self) -> HashMap<String, Table> {
        let guard = self.tables.read();
        guard
            .iter()
            .map(|t| (t.name().to_string(), t.clone()))
            .collect()
    }

    #[pyo3(signature = (bind, *, checkfirst=true))]
    pub fn create_all(
        &self,
        py: Python<'_>,
        bind: &Bound<'_, PyAny>,
        checkfirst: bool,
    ) -> PyResult<()> {
        let dia = bind_dialect(bind)?;
        let ordered = self.sorted_tables();
        let mut stmts = Vec::new();
        for table in &ordered {
            stmts.extend(ddl::compile_create_table_for(table, checkfirst, dia));
        }
        exec_ddl_statements(py, bind, &stmts)
    }

    #[pyo3(signature = (bind, *, checkfirst=true))]
    pub fn drop_all(
        &self,
        py: Python<'_>,
        bind: &Bound<'_, PyAny>,
        checkfirst: bool,
    ) -> PyResult<()> {
        let dia = bind_dialect(bind)?;
        let mut ordered = self.sorted_tables();
        ordered.reverse();
        let stmts: Vec<String> = ordered
            .iter()
            .map(|t| ddl::compile_drop_table_for(t, checkfirst, dia))
            .collect();
        exec_ddl_statements(py, bind, &stmts)
    }

    pub fn clear(&self) {
        self.tables.write().clear();
    }

    #[pyo3(signature = (bind, *, only=None))]
    pub fn reflect(
        slf: PyRef<'_, Self>,
        py: Python<'_>,
        bind: &Bound<'_, PyAny>,
        only: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<()> {
        let schema_mod = py.import("rusty_alchemy.schema")?;
        let reflect_fn = schema_mod.getattr("_reflect_metadata_into")?;
        match only {
            Some(o) => {
                reflect_fn.call1((slf, bind, o))?;
            }
            None => {
                reflect_fn.call1((slf, bind, py.None()))?;
            }
        }
        Ok(())
    }

    pub fn __repr__(&self) -> String {
        let count = self.tables.read().len();
        format!("MetaData(tables={count})")
    }
}

fn bind_dialect(bind: &Bound<'_, PyAny>) -> PyResult<&'static dyn crate::dialect::Dialect> {
    if bind.extract::<PyRef<'_, Engine>>().is_ok()
        || bind.extract::<PyRef<'_, Connection>>().is_ok()
    {
        return Ok(&crate::dialect::sqlite::SQLITE_DIALECT);
    }
    if let Ok(d_name) = bind.getattr("dialect_name") {
        if let Ok(name_str) = d_name.extract::<String>() {
            return Ok(crate::dialect::get_dialect(Some(name_str.as_str()))?);
        }
    }
    if let Ok(engine_attr) = bind.getattr("engine") {
        return bind_dialect(&engine_attr);
    }
    Ok(&crate::dialect::sqlite::SQLITE_DIALECT)
}

fn exec_ddl_statements(py: Python<'_>, bind: &Bound<'_, PyAny>, stmts: &[String]) -> PyResult<()> {
    if stmts.is_empty() {
        return Ok(());
    }
    let batch = stmts.join(";\n") + ";";
    if let Ok(engine) = bind.extract::<PyRef<'_, Engine>>() {
        let mut conn = engine.connect(py)?;
        conn.begin(py)?;
        match conn.execute_sql_str(py, &batch) {
            Ok(_) => {
                conn.commit(py)?;
                conn.close();
                return Ok(());
            }
            Err(e) => {
                let _ = conn.rollback(py);
                conn.close();
                return Err(e);
            }
        }
    }
    if let Ok(conn) = bind.extract::<PyRef<'_, Connection>>() {
        conn.execute_sql_str(py, &batch)?;
        return Ok(());
    }
    // Support Python Database wrapper holding `.engine`
    if let Ok(engine_attr) = bind.getattr("engine") {
        return exec_ddl_statements(py, &engine_attr, stmts);
    }
    // Support external Python DBAPI Engine / Connection
    if bind.getattr("execute").is_ok() {
        for s in stmts {
            bind.call_method1("execute", (s,))?;
        }
        return Ok(());
    }
    Err(
        RustyAlchemyError::Argument("bind must be an Engine, Connection, or Database".to_string())
            .into(),
    )
}

fn topo_sort_tables(tables: &[Table]) -> Vec<Table> {
    let mut name_to_idx: HashMap<&str, usize> = HashMap::new();
    for (idx, t) in tables.iter().enumerate() {
        name_to_idx.insert(t.name(), idx);
    }

    let mut visited = vec![false; tables.len()];
    let mut visiting = vec![false; tables.len()];
    let mut result = Vec::with_capacity(tables.len());

    fn dfs(
        idx: usize,
        tables: &[Table],
        name_to_idx: &HashMap<&str, usize>,
        visited: &mut [bool],
        visiting: &mut [bool],
        result: &mut Vec<Table>,
    ) {
        if visited[idx] || visiting[idx] {
            return;
        }
        visiting[idx] = true;
        for col in &tables[idx].inner.columns {
            if let Some(fk) = col.foreign_key() {
                if let Some((target_table, _)) = fk.target_parts() {
                    if let Some(&dep_idx) = name_to_idx.get(target_table) {
                        if dep_idx != idx {
                            dfs(dep_idx, tables, name_to_idx, visited, visiting, result);
                        }
                    }
                }
            }
        }
        visiting[idx] = false;
        visited[idx] = true;
        result.push(tables[idx].clone());
    }

    for i in 0..tables.len() {
        dfs(
            i,
            tables,
            &name_to_idx,
            &mut visited,
            &mut visiting,
            &mut result,
        );
    }
    result
}
