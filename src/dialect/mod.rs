pub mod sqlite;

pub trait Dialect: Send + Sync {
    fn name(&self) -> &'static str;
    fn quote_ident(&self, ident: &str) -> String;
    fn placeholder(&self, index: usize) -> String;
    fn supports_returning(&self) -> bool;
}
