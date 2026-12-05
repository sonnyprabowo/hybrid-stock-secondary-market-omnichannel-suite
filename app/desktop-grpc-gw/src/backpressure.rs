//! Bounded backpressure queue (max_queue = 10,000) shedding with HTTP 429 / 503.

use std::collections::VecDeque;
use std::fmt;

pub const MAX_QUEUE_DEPTH: usize = 10_000;
pub const ERR_BACKPRESSURE_SHED: &str = "ERR_BACKPRESSURE_SHED";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BackpressureShedError {
    pub http_status: u16,
    pub code: &'static str,
    pub message: String,
}

impl fmt::Display for BackpressureShedError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{} {}: {}", self.http_status, self.code, self.message)
    }
}

impl std::error::Error for BackpressureShedError {}

#[derive(Debug, Clone)]
pub struct BoundedOrderQueue<T> {
    max_queue: usize,
    items: VecDeque<T>,
}

impl<T> BoundedOrderQueue<T> {
    pub fn new(max_queue: usize) -> Self {
        Self {
            max_queue,
            items: VecDeque::with_capacity(max_queue.min(1024)),
        }
    }

    pub fn max_queue(&self) -> usize {
        self.max_queue
    }

    pub fn len(&self) -> usize {
        self.items.len()
    }

    pub fn is_empty(&self) -> bool {
        self.items.is_empty()
    }

    pub fn enqueue(&mut self, item: T) -> Result<(), BackpressureShedError> {
        if self.items.len() >= self.max_queue {
            return Err(BackpressureShedError {
                http_status: 429,
                code: ERR_BACKPRESSURE_SHED,
                message: format!(
                    "Inbound gRPC queue depth {} reached max_queue={}; shedding load",
                    self.items.len(),
                    self.max_queue
                ),
            });
        }
        self.items.push_back(item);
        Ok(())
    }

    pub fn dequeue(&mut self) -> Option<T> {
        self.items.pop_front()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn queue_sheds_at_max_queue_10000() {
        let mut q = BoundedOrderQueue::new(MAX_QUEUE_DEPTH);
        for i in 0..MAX_QUEUE_DEPTH {
            q.enqueue(i).expect("within capacity");
        }
        let err = q.enqueue(MAX_QUEUE_DEPTH).unwrap_err();
        assert_eq!(err.http_status, 429);
        assert_eq!(err.code, ERR_BACKPRESSURE_SHED);
    }
}
