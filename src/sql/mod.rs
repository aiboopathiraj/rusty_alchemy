pub mod cache;
pub mod compiler;
pub mod stmt;

use pyo3::exceptions::PyTypeError;
use pyo3::prelude::*;
use pyo3::types::PyTuple;

use crate::error::RustyAlchemyError;
use crate::schema::{extract_data_type, Column, Table};
use crate::sql::compiler::compile_select_cached;
use crate::sql::stmt::Select;
use crate::value::SqlValue;

#[derive(Clone, Debug, PartialEq)]
pub struct ColumnRef {
    pub table: Option<String>,
    pub column: String,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum BinaryOp {
    Eq,
    Ne,
    Lt,
    Le,
    Gt,
    Ge,
    And,
    Or,
    Like,
    NotLike,
    Add,
    Sub,
    Mul,
    Div,
}

impl BinaryOp {
    pub fn as_sql(&self) -> &'static str {
        match self {
            BinaryOp::Eq => "=",
            BinaryOp::Ne => "!=",
            BinaryOp::Lt => "<",
            BinaryOp::Le => "<=",
            BinaryOp::Gt => ">",
            BinaryOp::Ge => ">=",
            BinaryOp::And => "AND",
            BinaryOp::Or => "OR",
            BinaryOp::Like => "LIKE",
            BinaryOp::NotLike => "NOT LIKE",
            BinaryOp::Add => "+",
            BinaryOp::Sub => "-",
            BinaryOp::Mul => "*",
            BinaryOp::Div => "/",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum UnaryOp {
    Not,
    IsNull,
    IsNotNull,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum OrderDir {
    Asc,
    Desc,
}

#[derive(Clone, Debug, PartialEq)]
pub enum ExprNode {
    Column(ColumnRef),
    Literal(SqlValue),
    Binary {
        left: Box<ExprNode>,
        op: BinaryOp,
        right: Box<ExprNode>,
    },
    Unary {
        op: UnaryOp,
        expr: Box<ExprNode>,
    },
    InList {
        expr: Box<ExprNode>,
        items: Vec<ExprNode>,
        negated: bool,
    },
    Between {
        expr: Box<ExprNode>,
        low: Box<ExprNode>,
        high: Box<ExprNode>,
    },
    LikeEscape {
        expr: Box<ExprNode>,
        pattern: Box<ExprNode>,
        escape: char,
        negated: bool,
    },
    ILike {
        expr: Box<ExprNode>,
        pattern: Box<ExprNode>,
    },
    Function {
        name: String,
        args: Vec<ExprNode>,
        distinct: bool,
    },
    OrderBy {
        expr: Box<ExprNode>,
        dir: OrderDir,
    },
    Alias {
        expr: Box<ExprNode>,
        alias: String,
    },
    Case {
        whens: Vec<(ExprNode, ExprNode)>,
        else_expr: Option<Box<ExprNode>>,
    },
    Cast {
        expr: Box<ExprNode>,
        sql_type: String,
    },
    Distinct(Box<ExprNode>),
    Subquery {
        sql: String,
        params: Vec<SqlValue>,
    },
    InSubquery {
        expr: Box<ExprNode>,
        sql: String,
        params: Vec<SqlValue>,
        negated: bool,
    },
    Exists {
        sql: String,
        params: Vec<SqlValue>,
    },
    Raw(String),
}

pub fn extract_expr_node(obj: &Bound<'_, PyAny>) -> PyResult<ExprNode> {
    Ok(extract_expr_with_tables(obj)?.0)
}

pub fn extract_expr_with_tables(obj: &Bound<'_, PyAny>) -> PyResult<(ExprNode, Vec<Table>)> {
    if let Ok(expr) = obj.extract::<PyRef<'_, Expr>>() {
        return Ok((expr.node.clone(), expr.tables.clone()));
    }
    if let Ok(col) = obj.extract::<PyRef<'_, Column>>() {
        let e = col.to_expr();
        return Ok((e.node, e.tables));
    }
    // Support Python ORM instrumented column descriptors holding `_column`
    if let Ok(inner_col) = obj.getattr("_column") {
        if let Ok(col) = inner_col.extract::<PyRef<'_, Column>>() {
            let e = col.to_expr();
            return Ok((e.node, e.tables));
        }
    }
    let val = SqlValue::from_py(obj)?;
    Ok((ExprNode::Literal(val), Vec::new()))
}

#[pyclass(name = "Expr", module = "rusty_alchemy._core")]
#[derive(Clone, Debug)]
pub struct Expr {
    pub node: ExprNode,
    pub tables: Vec<Table>,
}

impl Expr {
    pub fn new(node: ExprNode) -> Self {
        Self {
            node,
            tables: Vec::new(),
        }
    }

    pub fn with_tables(node: ExprNode, tables: Vec<Table>) -> Self {
        Self { node, tables }
    }

    fn binary(&self, op: BinaryOp, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        let (rhs, rhs_tables) = extract_expr_with_tables(other)?;
        let mut tables = self.tables.clone();
        tables.extend(rhs_tables);
        Ok(Self::with_tables(
            ExprNode::Binary {
                left: Box::new(self.node.clone()),
                op,
                right: Box::new(rhs),
            },
            tables,
        ))
    }
}

#[pymethods]
impl Expr {
    pub fn __eq__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        if other.is_none() {
            return Ok(Self::new(ExprNode::Unary {
                op: UnaryOp::IsNull,
                expr: Box::new(self.node.clone()),
            }));
        }
        self.binary(BinaryOp::Eq, other)
    }

    pub fn __ne__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        if other.is_none() {
            return Ok(Self::new(ExprNode::Unary {
                op: UnaryOp::IsNotNull,
                expr: Box::new(self.node.clone()),
            }));
        }
        self.binary(BinaryOp::Ne, other)
    }

    pub fn __lt__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        self.binary(BinaryOp::Lt, other)
    }

    pub fn __le__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        self.binary(BinaryOp::Le, other)
    }

    pub fn __gt__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        self.binary(BinaryOp::Gt, other)
    }

    pub fn __ge__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        self.binary(BinaryOp::Ge, other)
    }

    pub fn __and__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        self.binary(BinaryOp::And, other)
    }

    pub fn __or__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        self.binary(BinaryOp::Or, other)
    }

    pub fn __add__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        self.binary(BinaryOp::Add, other)
    }

    pub fn __sub__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        self.binary(BinaryOp::Sub, other)
    }

    pub fn __mul__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        self.binary(BinaryOp::Mul, other)
    }

    pub fn __truediv__(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        self.binary(BinaryOp::Div, other)
    }

    pub fn __invert__(&self) -> Self {
        Self::with_tables(
            ExprNode::Unary {
                op: UnaryOp::Not,
                expr: Box::new(self.node.clone()),
            },
            self.tables.clone(),
        )
    }

    pub fn __bool__(&self) -> PyResult<bool> {
        Err(PyTypeError::new_err(
            "Boolean value of SQL expression is not defined; use &, |, ~ or and_(), or_(), not_()",
        ))
    }

    pub fn __hash__(&self) -> isize {
        self as *const Self as isize
    }

    pub fn in_(&self, items: &Bound<'_, PyAny>) -> PyResult<Self> {
        if let Ok(sel) = items.extract::<PyRef<'_, Select>>() {
            let compiled = compile_select_cached(&sel, None)?;
            return Ok(Self::new(ExprNode::InSubquery {
                expr: Box::new(self.node.clone()),
                sql: compiled.sql,
                params: compiled.params,
                negated: false,
            }));
        }
        let mut nodes = Vec::new();
        for item in items.try_iter()? {
            nodes.push(extract_expr_node(&item?)?);
        }
        Ok(Self::new(ExprNode::InList {
            expr: Box::new(self.node.clone()),
            items: nodes,
            negated: false,
        }))
    }

    pub fn not_in(&self, items: &Bound<'_, PyAny>) -> PyResult<Self> {
        if let Ok(sel) = items.extract::<PyRef<'_, Select>>() {
            let compiled = compile_select_cached(&sel, None)?;
            return Ok(Self::new(ExprNode::InSubquery {
                expr: Box::new(self.node.clone()),
                sql: compiled.sql,
                params: compiled.params,
                negated: true,
            }));
        }
        let mut nodes = Vec::new();
        for item in items.try_iter()? {
            nodes.push(extract_expr_node(&item?)?);
        }
        Ok(Self::new(ExprNode::InList {
            expr: Box::new(self.node.clone()),
            items: nodes,
            negated: true,
        }))
    }

    pub fn like(&self, pattern: &str) -> Self {
        Self::new(ExprNode::Binary {
            left: Box::new(self.node.clone()),
            op: BinaryOp::Like,
            right: Box::new(ExprNode::Literal(SqlValue::Text(pattern.to_string()))),
        })
    }

    pub fn not_like(&self, pattern: &str) -> Self {
        Self::new(ExprNode::Binary {
            left: Box::new(self.node.clone()),
            op: BinaryOp::NotLike,
            right: Box::new(ExprNode::Literal(SqlValue::Text(pattern.to_string()))),
        })
    }

    pub fn ilike(&self, pattern: &str) -> Self {
        Self::new(ExprNode::ILike {
            expr: Box::new(self.node.clone()),
            pattern: Box::new(ExprNode::Literal(SqlValue::Text(pattern.to_string()))),
        })
    }

    pub fn contains(&self, substring: &str) -> Self {
        let escaped = escape_like_literal(substring);
        Self::new(ExprNode::LikeEscape {
            expr: Box::new(self.node.clone()),
            pattern: Box::new(ExprNode::Literal(SqlValue::Text(format!("%{escaped}%")))),
            escape: '\\',
            negated: false,
        })
    }

    pub fn startswith(&self, prefix: &str) -> Self {
        let escaped = escape_like_literal(prefix);
        Self::new(ExprNode::LikeEscape {
            expr: Box::new(self.node.clone()),
            pattern: Box::new(ExprNode::Literal(SqlValue::Text(format!("{escaped}%")))),
            escape: '\\',
            negated: false,
        })
    }

    pub fn endswith(&self, suffix: &str) -> Self {
        let escaped = escape_like_literal(suffix);
        Self::new(ExprNode::LikeEscape {
            expr: Box::new(self.node.clone()),
            pattern: Box::new(ExprNode::Literal(SqlValue::Text(format!("%{escaped}")))),
            escape: '\\',
            negated: false,
        })
    }

    pub fn is_(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        if other.is_none() {
            return Ok(Self::new(ExprNode::Unary {
                op: UnaryOp::IsNull,
                expr: Box::new(self.node.clone()),
            }));
        }
        self.binary(BinaryOp::Eq, other)
    }

    pub fn is_not(&self, other: &Bound<'_, PyAny>) -> PyResult<Self> {
        if other.is_none() {
            return Ok(Self::new(ExprNode::Unary {
                op: UnaryOp::IsNotNull,
                expr: Box::new(self.node.clone()),
            }));
        }
        self.binary(BinaryOp::Ne, other)
    }

    pub fn between(&self, low: &Bound<'_, PyAny>, high: &Bound<'_, PyAny>) -> PyResult<Self> {
        Ok(Self::new(ExprNode::Between {
            expr: Box::new(self.node.clone()),
            low: Box::new(extract_expr_node(low)?),
            high: Box::new(extract_expr_node(high)?),
        }))
    }

    pub fn asc(&self) -> Self {
        Self::with_tables(
            ExprNode::OrderBy {
                expr: Box::new(self.node.clone()),
                dir: OrderDir::Asc,
            },
            self.tables.clone(),
        )
    }

    pub fn desc(&self) -> Self {
        Self::with_tables(
            ExprNode::OrderBy {
                expr: Box::new(self.node.clone()),
                dir: OrderDir::Desc,
            },
            self.tables.clone(),
        )
    }

    pub fn label(&self, alias: &str) -> Self {
        Self::with_tables(
            ExprNode::Alias {
                expr: Box::new(self.node.clone()),
                alias: alias.to_string(),
            },
            self.tables.clone(),
        )
    }

    pub fn distinct(&self) -> PyResult<Self> {
        match &self.node {
            ExprNode::Function { name, args, .. } => Ok(Self::new(ExprNode::Function {
                name: name.clone(),
                args: args.clone(),
                distinct: true,
            })),
            _ => Err(RustyAlchemyError::Argument(
                "distinct() on Expr is supported on SQL function calls".to_string(),
            )
            .into()),
        }
    }

    pub fn __repr__(&self) -> String {
        format!("Expr({:?})", self.node)
    }
}

fn escape_like_literal(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        if matches!(ch, '\\' | '%' | '_') {
            out.push('\\');
        }
        out.push(ch);
    }
    out
}

#[pyfunction]
#[pyo3(signature = (*clauses))]
pub fn and_(clauses: &Bound<'_, PyTuple>) -> PyResult<Expr> {
    combine_logical(clauses, BinaryOp::And)
}

#[pyfunction]
#[pyo3(signature = (*clauses))]
pub fn or_(clauses: &Bound<'_, PyTuple>) -> PyResult<Expr> {
    combine_logical(clauses, BinaryOp::Or)
}

#[pyfunction]
pub fn not_(clause: &Bound<'_, PyAny>) -> PyResult<Expr> {
    let node = extract_expr_node(clause)?;
    Ok(Expr::new(ExprNode::Unary {
        op: UnaryOp::Not,
        expr: Box::new(node),
    }))
}

#[pyfunction]
pub fn asc(expr: &Bound<'_, PyAny>) -> PyResult<Expr> {
    let node = extract_expr_node(expr)?;
    Ok(Expr::new(ExprNode::OrderBy {
        expr: Box::new(node),
        dir: OrderDir::Asc,
    }))
}

#[pyfunction]
pub fn desc(expr: &Bound<'_, PyAny>) -> PyResult<Expr> {
    let node = extract_expr_node(expr)?;
    Ok(Expr::new(ExprNode::OrderBy {
        expr: Box::new(node),
        dir: OrderDir::Desc,
    }))
}

#[pyfunction]
pub fn literal(value: &Bound<'_, PyAny>) -> PyResult<Expr> {
    let val = SqlValue::from_py(value)?;
    Ok(Expr::new(ExprNode::Literal(val)))
}

#[pyfunction]
pub fn text(sql: &str) -> Expr {
    Expr::new(ExprNode::Raw(sql.to_string()))
}

#[pyfunction]
pub fn null() -> Expr {
    Expr::new(ExprNode::Raw("NULL".to_string()))
}

#[pyfunction(name = "true")]
pub fn sql_true() -> Expr {
    Expr::new(ExprNode::Literal(SqlValue::Bool(true)))
}

#[pyfunction(name = "false")]
pub fn sql_false() -> Expr {
    Expr::new(ExprNode::Literal(SqlValue::Bool(false)))
}

#[pyfunction]
pub fn distinct(expr: &Bound<'_, PyAny>) -> PyResult<Expr> {
    let (node, tables) = extract_expr_with_tables(expr)?;
    Ok(Expr::with_tables(
        ExprNode::Distinct(Box::new(node)),
        tables,
    ))
}

#[pyfunction]
pub fn between(
    expr: &Bound<'_, PyAny>,
    low: &Bound<'_, PyAny>,
    high: &Bound<'_, PyAny>,
) -> PyResult<Expr> {
    let (node, mut tables) = extract_expr_with_tables(expr)?;
    let (low_node, low_tables) = extract_expr_with_tables(low)?;
    let (high_node, high_tables) = extract_expr_with_tables(high)?;
    tables.extend(low_tables);
    tables.extend(high_tables);
    Ok(Expr::with_tables(
        ExprNode::Between {
            expr: Box::new(node),
            low: Box::new(low_node),
            high: Box::new(high_node),
        },
        tables,
    ))
}

#[pyfunction]
pub fn cast(expr: &Bound<'_, PyAny>, target_type: &Bound<'_, PyAny>) -> PyResult<Expr> {
    let (node, tables) = extract_expr_with_tables(expr)?;
    let dt = extract_data_type(target_type)?;
    Ok(Expr::with_tables(
        ExprNode::Cast {
            expr: Box::new(node),
            sql_type: dt.to_sqlite_sql().to_string(),
        },
        tables,
    ))
}

#[pyfunction]
#[pyo3(signature = (*whens, else_=None))]
pub fn case(whens: &Bound<'_, PyTuple>, else_: Option<&Bound<'_, PyAny>>) -> PyResult<Expr> {
    if whens.is_empty() {
        return Err(RustyAlchemyError::Argument(
            "case() requires at least one (condition, value) pair".to_string(),
        )
        .into());
    }
    let mut parsed_whens = Vec::with_capacity(whens.len());
    let mut tables = Vec::new();
    for item in whens.iter() {
        let pair = item.cast::<PyTuple>()?;
        if pair.len() != 2 {
            return Err(RustyAlchemyError::Argument(
                "Each case() condition must be a (condition, value) 2-tuple".to_string(),
            )
            .into());
        }
        let (cond, cond_tables) = extract_expr_with_tables(&pair.get_item(0)?)?;
        let (val, val_tables) = extract_expr_with_tables(&pair.get_item(1)?)?;
        tables.extend(cond_tables);
        tables.extend(val_tables);
        parsed_whens.push((cond, val));
    }
    let else_expr = match else_ {
        Some(e) => {
            let (node, e_tables) = extract_expr_with_tables(e)?;
            tables.extend(e_tables);
            Some(Box::new(node))
        }
        None => None,
    };
    Ok(Expr::with_tables(
        ExprNode::Case {
            whens: parsed_whens,
            else_expr,
        },
        tables,
    ))
}

#[pyfunction]
pub fn exists(stmt: &Bound<'_, PyAny>) -> PyResult<Expr> {
    let sel = stmt.extract::<PyRef<'_, Select>>()?;
    let compiled = compile_select_cached(&sel, None)?;
    Ok(Expr::new(ExprNode::Exists {
        sql: compiled.sql,
        params: compiled.params,
    }))
}

fn combine_logical(clauses: &Bound<'_, PyTuple>, op: BinaryOp) -> PyResult<Expr> {
    if clauses.is_empty() {
        return Err(RustyAlchemyError::Argument(
            "and_/or_ requires at least one expression".to_string(),
        )
        .into());
    }
    let mut iter = clauses.iter();
    let first = iter.next().expect("non-empty");
    let mut acc = extract_expr_node(&first)?;
    for item in iter {
        let rhs = extract_expr_node(&item)?;
        acc = ExprNode::Binary {
            left: Box::new(acc),
            op,
            right: Box::new(rhs),
        };
    }
    Ok(Expr::new(acc))
}

#[pyclass(name = "SqlFunction", module = "rusty_alchemy._core")]
#[derive(Clone)]
pub struct SqlFunction {
    name: String,
}

#[pymethods]
impl SqlFunction {
    #[pyo3(signature = (*args))]
    pub fn __call__(&self, args: &Bound<'_, PyTuple>) -> PyResult<Expr> {
        let mut parsed_args = Vec::with_capacity(args.len());
        let mut tables = Vec::new();
        for item in args.iter() {
            let (node, item_tables) = extract_expr_with_tables(&item)?;
            parsed_args.push(node);
            tables.extend(item_tables);
        }
        Ok(Expr::with_tables(
            ExprNode::Function {
                name: self.name.to_ascii_uppercase(),
                args: parsed_args,
                distinct: false,
            },
            tables,
        ))
    }
}

#[pyclass(name = "FuncNamespace", module = "rusty_alchemy._core")]
#[derive(Clone, Default)]
pub struct FuncNamespace;

#[pymethods]
impl FuncNamespace {
    #[new]
    pub fn new() -> Self {
        Self
    }

    pub fn __getattr__(&self, name: &str) -> PyResult<SqlFunction> {
        if !name.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
            return Err(
                RustyAlchemyError::Argument(format!("Invalid SQL function name '{name}'")).into(),
            );
        }
        Ok(SqlFunction {
            name: name.to_string(),
        })
    }
}
