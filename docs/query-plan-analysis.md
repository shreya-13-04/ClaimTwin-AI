# ClaimTwin AI – PostgreSQL Query Plan Analysis (`EXPLAIN ANALYZE`)

**Environment:** PostgreSQL 16 (`claimtwin-postgres`, Docker)  
**Dataset Loaded:** `50,000` rows in `claim_history`, `70` rows in `claims`, `61` rows in `bills`, `75` rows in `employees`, `20` rows in `policy_rules` (statistics refreshed via `ANALYZE;`).

---

## Summary of Measured Index Impact (`claim_history`, 50,000 Rows)

| Workload Pattern | Index Added | Plan Before -> After | Execution Time Before -> After | Shared Buffers Before -> After |
| :--- | :--- | :--- | :---: | :---: |
| 1. Employee & date range | `idx_claim_history_employee_date (employee_id, expense_date DESC)` | `Seq Scan` -> `Bitmap Index Scan` + `Bitmap Heap Scan` | `6.241 ms` -> `0.954 ms` | `1,886` -> `246` (`242 hit + 4 read`) |
| 2. Duplicate bill lookup | `idx_claim_history_bill_lookup (vendor_normalized, bill_number, expense_date, amount)` | `Seq Scan` -> `Index Scan` | `3.246 ms` -> `0.060 ms` | `1,883` -> `6` (`3 hit + 3 read`) |
| 3. Category & date aggregation | `idx_claim_history_category_date (category, expense_date)` | `Seq Scan` + `Sort` + `GroupAggregate` -> `Bitmap Index Scan` + `HashAggregate` | `4.622 ms` -> `1.192 ms` | `1,883` -> `417` (`414 hit + 3 read`) |

---

## 1. Historical Expenses by Employee and Date Range

### Query
```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT history_id, expense_date, vendor, amount, category
FROM claim_history
WHERE employee_id = 'e1c83f3f-5cf2-53c5-9b14-7eee84453f5b'
  AND expense_date BETWEEN DATE '2026-01-01' AND DATE '2026-06-30'
ORDER BY expense_date DESC;
```

### Plan Before Indexing
```text
 Sort  (cost=2769.76..2770.48 rows=288 width=51) (actual time=6.131..6.141 rows=268 loops=1)
   Sort Key: expense_date DESC
   Sort Method: quicksort  Memory: 45kB
   Buffers: shared hit=1886
   ->  Seq Scan on claim_history  (cost=0.00..2758.00 rows=288 width=51) (actual time=1.110..6.040 rows=268 loops=1)
         Filter: ((expense_date >= '2026-01-01'::date) AND (expense_date <= '2026-06-30'::date) AND (employee_id = 'e1c83f3f-5cf2-53c5-9b14-7eee84453f5b'::uuid))
         Rows Removed by Filter: 49732
         Buffers: shared hit=1883
 Planning Time: 0.962 ms
 Execution Time: 6.241 ms
```

### Plan After Adding `idx_claim_history_employee_date`
```text
 Sort  (cost=786.34..787.05 rows=284 width=51) (actual time=0.843..0.852 rows=268 loops=1)
   Sort Key: expense_date DESC
   Sort Method: quicksort  Memory: 45kB
   Buffers: shared hit=242 read=4
   ->  Bitmap Heap Scan on claim_history  (cost=8.04..774.77 rows=284 width=51) (actual time=0.129..0.759 rows=268 loops=1)
         Recheck Cond: ((employee_id = 'e1c83f3f-5cf2-53c5-9b14-7eee84453f5b'::uuid) AND (expense_date >= '2026-01-01'::date) AND (expense_date <= '2026-06-30'::date))
         Heap Blocks: exact=239
         Buffers: shared hit=239 read=4
         ->  Bitmap Index Scan on idx_claim_history_employee_date  (cost=0.00..7.97 rows=284 width=0) (actual time=0.101..0.101 rows=268 loops=1)
               Index Cond: ((employee_id = 'e1c83f3f-5cf2-53c5-9b14-7eee84453f5b'::uuid) AND (expense_date >= '2026-01-01'::date) AND (expense_date <= '2026-06-30'::date))
               Buffers: shared read=4
 Planning Time: 0.988 ms
 Execution Time: 0.954 ms
```

**Explanation:** Without the composite index, PostgreSQL scanned all 1,883 heap pages and discarded 49,732 non-matching rows (`6.241 ms`). With `idx_claim_history_employee_date`, PostgreSQL pinpoints the 268 matching TIDs in 4 index pages (`0.101 ms`) and fetches only the 239 matching heap blocks (`0.954 ms`, ~6.5x faster).

---

## 2. Duplicate Bill Lookup by Vendor, Bill Number, Date, and Amount

### Query
```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT history_id, employee_id, bill_number
FROM claim_history
WHERE vendor_normalized = 'deccan crest inn'
  AND bill_number = 'HIST-2025-000001'
  AND expense_date = DATE '2025-11-13'
  AND amount = 3405.41;
```

### Plan Before Indexing
```text
 Seq Scan on claim_history  (cost=0.00..2883.00 rows=1 width=49) (actual time=0.246..3.237 rows=3 loops=1)
   Filter: (((vendor_normalized)::text = 'deccan crest inn'::text) AND ((bill_number)::text = 'HIST-2025-000001'::text) AND (expense_date = '2025-11-13'::date) AND (amount = 3405.41))
   Rows Removed by Filter: 49997
   Buffers: shared hit=1883
 Planning Time: 0.109 ms
 Execution Time: 3.246 ms
```

### Plan After Adding `idx_claim_history_bill_lookup`
```text
 Index Scan using idx_claim_history_bill_lookup on claim_history  (cost=0.41..8.44 rows=1 width=49) (actual time=0.035..0.045 rows=3 loops=1)
   Index Cond: (((vendor_normalized)::text = 'deccan crest inn'::text) AND ((bill_number)::text = 'HIST-2025-000001'::text) AND (expense_date = '2025-11-13'::date) AND (amount = 3405.41))
   Buffers: shared hit=3 read=3
 Planning Time: 0.126 ms
 Execution Time: 0.060 ms
```

**Explanation:** Point lookup over `(vendor_normalized, bill_number, expense_date, amount)` drops from a full 50,000-row sequential scan (`1,883` buffers, `3.246 ms`) to a B-tree `Index Scan` reading only `6` buffers (`0.060 ms`, ~54x faster).

---

## 3. Expense History by Category and Date

### Query
```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT expense_date, COUNT(*) AS tx_count, SUM(amount) AS total_amount
FROM claim_history
WHERE category = 'meals'
  AND expense_date BETWEEN DATE '2026-07-01' AND DATE '2026-07-15'
GROUP BY expense_date
ORDER BY expense_date;
```

### Plan Before Indexing
```text
 GroupAggregate  (cost=2779.53..2788.61 rows=340 width=44) (actual time=4.506..4.580 rows=15 loops=1)
   Group Key: expense_date
   Buffers: shared hit=1883
   ->  Sort  (cost=2779.53..2780.74 rows=483 width=10) (actual time=4.488..4.507 rows=518 loops=1)
         Sort Key: expense_date
         Sort Method: quicksort  Memory: 45kB
         Buffers: shared hit=1883
         ->  Seq Scan on claim_history  (cost=0.00..2758.00 rows=483 width=10) (actual time=0.254..4.405 rows=518 loops=1)
               Filter: ((expense_date >= '2026-07-01'::date) AND (expense_date <= '2026-07-15'::date) AND ((category)::text = 'meals'::text))
               Rows Removed by Filter: 49482
               Buffers: shared hit=1883
 Planning Time: 0.158 ms
 Execution Time: 4.622 ms
```

### Plan After Adding `idx_claim_history_category_date`
```text
 Sort  (cost=1169.73..1170.60 rows=349 width=44) (actual time=1.135..1.137 rows=15 loops=1)
   Sort Key: expense_date
   Sort Method: quicksort  Memory: 25kB
   Buffers: shared hit=414 read=3
   ->  HashAggregate  (cost=1150.62..1154.99 rows=349 width=44) (actual time=1.114..1.120 rows=15 loops=1)
         Group Key: expense_date
         Batches: 1  Memory Usage: 37kB
         Buffers: shared hit=414 read=3
         ->  Bitmap Heap Scan on claim_history  (cost=10.69..1146.86 rows=502 width=10) (actual time=0.116..0.988 rows=518 loops=1)
               Recheck Cond: (((category)::text = 'meals'::text) AND (expense_date >= '2026-07-01'::date) AND (expense_date <= '2026-07-15'::date))
               Heap Blocks: exact=414
               Buffers: shared hit=414 read=3
               ->  Bitmap Index Scan on idx_claim_history_category_date  (cost=0.00..10.56 rows=502 width=0) (actual time=0.074..0.075 rows=518 loops=1)
                     Index Cond: (((category)::text = 'meals'::text) AND (expense_date >= '2026-07-01'::date) AND (expense_date <= '2026-07-15'::date))
                     Buffers: shared read=3
 Planning Time: 0.217 ms
 Execution Time: 1.192 ms
```

**Explanation:** `idx_claim_history_category_date` narrows the scan from 1,883 pages (removing 49,482 rows) down to 417 buffers (`1.192 ms`, ~3.9x faster), and enables `HashAggregate` over the 518 matching rows.

---

## 4. Transactional `daily_meal_aggregation.sql` Plan (`claims` + `bills` + `employees`)

Observed `EXPLAIN (ANALYZE, BUFFERS)` for [`database/queries/daily_meal_aggregation.sql`](../database/queries/daily_meal_aggregation.sql) on the 70 dev claims (`61` complete bills):

```text
 Sort  (cost=12.92..12.93 rows=2 width=75) (actual time=0.209..0.211 rows=15 loops=1)
   ->  GroupAggregate  (cost=12.86..12.91 rows=2 width=75) (actual time=0.166..0.176 rows=15 loops=1)
         ->  Sort  (cost=12.86..12.87 rows=2 width=57) (actual time=0.159..0.161 rows=19 loops=1)
               ->  Nested Loop  (cost=8.08..12.85 rows=2 width=57) (actual time=0.114..0.139 rows=19 loops=1)
                     ->  Hash Join  (cost=7.94..12.18 rows=2 width=42) (actual time=0.106..0.121 rows=19 loops=1)
                           ->  Seq Scan on claims c  (actual time=0.012..0.021 rows=70 loops=1)
                           ->  Hash -> Seq Scan on bills b  (actual time=0.039..0.076 rows=19 loops=1)
                     ->  Index Scan using employees_pkey on employees e  (actual time=0.001..0.001 rows=1 loops=19)
 Execution Time: 0.317 ms
```

**Explanation:** At 70 claims (3 heap pages) and 61 bills (7 heap pages), PostgreSQL's cost-based planner intentionally prefers sequential scans + `Hash Join` (`0.317 ms`) over index random I/O, while using `employees_pkey` for the `Nested Loop` lookup. Note also that `WHERE LOWER(b.category) IN ('meal', 'meals')` prevents using a plain `(category, bill_date)` B-tree index unless normalized lowercase values are stored at write time—which the synthetic generator and loader now enforce (`meals`).
