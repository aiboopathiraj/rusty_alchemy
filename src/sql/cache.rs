use std::collections::{HashMap, VecDeque};
use std::sync::Arc;

use parking_lot::Mutex;

const DEFAULT_CACHE_CAPACITY: usize = 4096;

struct CacheInner {
    map: HashMap<String, String>,
    order: VecDeque<String>,
    capacity: usize,
    hits: u64,
    misses: u64,
}

#[derive(Clone)]
pub struct SqlCompileCache {
    inner: Arc<Mutex<CacheInner>>,
}

impl Default for SqlCompileCache {
    fn default() -> Self {
        Self::new(DEFAULT_CACHE_CAPACITY)
    }
}

impl SqlCompileCache {
    pub fn new(capacity: usize) -> Self {
        Self {
            inner: Arc::new(Mutex::new(CacheInner {
                map: HashMap::with_capacity(capacity.min(512)),
                order: VecDeque::with_capacity(capacity.min(512)),
                capacity,
                hits: 0,
                misses: 0,
            })),
        }
    }

    pub fn get(&self, key: &str) -> Option<String> {
        let mut guard = self.inner.lock();
        if let Some(sql) = guard.map.get(key).cloned() {
            guard.hits += 1;
            Some(sql)
        } else {
            guard.misses += 1;
            None
        }
    }

    pub fn insert(&self, key: String, sql: String) {
        let mut guard = self.inner.lock();
        if guard.capacity == 0 {
            return;
        }
        if guard.map.contains_key(&key) {
            return;
        }
        if guard.map.len() >= guard.capacity {
            if let Some(oldest) = guard.order.pop_front() {
                guard.map.remove(&oldest);
            }
        }
        guard.order.push_back(key.clone());
        guard.map.insert(key, sql);
    }

    pub fn stats(&self) -> (u64, u64, usize) {
        let guard = self.inner.lock();
        (guard.hits, guard.misses, guard.map.len())
    }

    pub fn clear(&self) {
        let mut guard = self.inner.lock();
        guard.map.clear();
        guard.order.clear();
        guard.hits = 0;
        guard.misses = 0;
    }
}
