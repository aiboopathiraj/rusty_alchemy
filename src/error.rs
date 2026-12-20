use pyo3::create_exception;
use pyo3::exceptions::PyException;
use pyo3::prelude::*;
use thiserror::Error;

create_exception!(rusty_alchemy._core, SQLAlchemyError, PyException);
create_exception!(rusty_alchemy._core, DatabaseError, SQLAlchemyError);
create_exception!(rusty_alchemy._core, OperationalError, DatabaseError);
create_exception!(rusty_alchemy._core, IntegrityError, DatabaseError);
create_exception!(rusty_alchemy._core, ProgrammingError, DatabaseError);
create_exception!(rusty_alchemy._core, ArgumentError, SQLAlchemyError);
create_exception!(rusty_alchemy._core, NoResultFound, SQLAlchemyError);
create_exception!(rusty_alchemy._core, MultipleResultsFound, SQLAlchemyError);

#[derive(Error, Debug)]
pub enum RustyAlchemyError {
    #[error("Operational error: {0}")]
    Operational(String),
    #[error("Integrity error: {0}")]
    Integrity(String),
    #[error("Programming error: {0}")]
    Programming(String),
    #[error("Argument error: {0}")]
    Argument(String),
    #[error("No row was found when one was required: {0}")]
    NoResultFound(String),
    #[error("Multiple rows were found when one or none was required: {0}")]
    MultipleResultsFound(String),
    #[error("Database error: {0}")]
    Database(String),
}

pub type Result<T> = std::result::Result<T, RustyAlchemyError>;

impl From<RustyAlchemyError> for PyErr {
    fn from(err: RustyAlchemyError) -> Self {
        match err {
            RustyAlchemyError::Operational(msg) => OperationalError::new_err(msg),
            RustyAlchemyError::Integrity(msg) => IntegrityError::new_err(msg),
            RustyAlchemyError::Programming(msg) => ProgrammingError::new_err(msg),
            RustyAlchemyError::Argument(msg) => ArgumentError::new_err(msg),
            RustyAlchemyError::NoResultFound(msg) => NoResultFound::new_err(msg),
            RustyAlchemyError::MultipleResultsFound(msg) => MultipleResultsFound::new_err(msg),
            RustyAlchemyError::Database(msg) => DatabaseError::new_err(msg),
        }
    }
}

impl From<rusqlite::Error> for RustyAlchemyError {
    fn from(err: rusqlite::Error) -> Self {
        match &err {
            rusqlite::Error::QueryReturnedNoRows => {
                RustyAlchemyError::NoResultFound("No row returned".to_string())
            }
            rusqlite::Error::QueryReturnedMoreThanOneRow => {
                RustyAlchemyError::MultipleResultsFound("More than one row returned".to_string())
            }
            rusqlite::Error::SqliteFailure(ffi_err, detail) => {
                let msg = detail
                    .clone()
                    .unwrap_or_else(|| err.to_string());
                match ffi_err.code {
                    rusqlite::ErrorCode::ConstraintViolation => {
                        RustyAlchemyError::Integrity(msg)
                    }
                    rusqlite::ErrorCode::ApiMisuse
                    | rusqlite::ErrorCode::SchemaChanged => {
                        RustyAlchemyError::Programming(msg)
                    }
                    _ => {
                        let lower = msg.to_lowercase();
                        if lower.contains("no such table")
                            || lower.contains("no such column")
                            || lower.contains("syntax error")
                        {
                            RustyAlchemyError::Programming(msg)
                        } else if lower.contains("constraint") || lower.contains("unique") {
                            RustyAlchemyError::Integrity(msg)
                        } else {
                            RustyAlchemyError::Operational(msg)
                        }
                    }
                }
            }
            rusqlite::Error::InvalidParameterName(name) => {
                RustyAlchemyError::Argument(format!("Invalid SQL parameter name: {name}"))
            }
            rusqlite::Error::InvalidParameterCount(expected, got) => {
                RustyAlchemyError::Argument(format!(
                    "SQL parameter count mismatch: expected {expected}, got {got}"
                ))
            }
            rusqlite::Error::SqlInputError { msg, sql, .. } => {
                RustyAlchemyError::Programming(format!("{msg} in SQL: {sql}"))
            }
            _ => RustyAlchemyError::Database(err.to_string()),
        }
    }
}

pub fn register_exceptions(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    m.add("SQLAlchemyError", py.get_type::<SQLAlchemyError>())?;
    m.add("DatabaseError", py.get_type::<DatabaseError>())?;
    m.add("OperationalError", py.get_type::<OperationalError>())?;
    m.add("IntegrityError", py.get_type::<IntegrityError>())?;
    m.add("ProgrammingError", py.get_type::<ProgrammingError>())?;
    m.add("ArgumentError", py.get_type::<ArgumentError>())?;
    m.add("NoResultFound", py.get_type::<NoResultFound>())?;
    m.add("MultipleResultsFound", py.get_type::<MultipleResultsFound>())?;
    Ok(())
}
