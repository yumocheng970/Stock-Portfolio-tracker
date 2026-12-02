# COMMENT ON for tables and indexes

## What / 做了什么
- EN: `pg_dump` throws away `--` comments, so the index justifications were missing from the
  dump. `COMMENT ON` stores a comment *in the catalog* (`pg_description`), so pg_dump writes it
  back out. New file `db/schema/03_comments.sql`: one `COMMENT ON TABLE` per table (11) and a
  `COMMENT ON INDEX` for the 3 secondary indexes.
- 中文：`pg_dump` 会丢掉 `--` 注释，所以 dump 里没有索引的理由。`COMMENT ON` 把注释存进系统目录
  (`pg_description`)，pg_dump 会把它导出来。新文件 `db/schema/03_comments.sql`：11 张表各一条
  `COMMENT ON TABLE`，3 个二级索引各一条 `COMMENT ON INDEX`。

## Why it is in db/apply.sql / 为什么放在 apply.sql
- EN: `COMMENT ON` simply overwrites the old comment, so running it twice is safe (idempotent).
  The rule: table files go in reset.sql, everything else in apply.sql. Putting it in apply.sql
  means both `reset.sql` (which includes apply.sql) and `make apply-db` (real DB) create them.
- 中文：`COMMENT ON` 直接覆盖旧注释，重复运行没问题（幂等）。放在 apply.sql 里，
  reset.sql 和 `make apply-db` 都会执行。

## Tiny example / 小例子
```sql
COMMENT ON TABLE sector IS 'Lookup: industry sector ...';
SELECT obj_description('sector'::regclass, 'pg_class');   -- -> 'Lookup: industry sector ...'
```
`''` inside a string is one `'` (e.g. `trade''s`). Adjacent string literals separated by a newline
are joined into one string ('a' newline 'b' = 'ab'), which keeps the long index comments readable.
相邻、中间有换行的字符串常量会被拼成一个字符串。

## Tests / 测试
db/tests/test_schema.sql #344-345: all 11 public tables have a comment; the 3 indexes have one
(`obj_description(..., 'pg_class')`, `to_regclass('name')` = the index's oid).

## Design problem found / 发现的问题
EN: no query looks investors up by `LOWER(email)` (no login), so the old `--` comment's
"speeds up login-style lookups" was not true. The index is justified by enforcing
case-insensitive uniqueness. 中文：没有查询按 `LOWER(email)` 查找投资者，这个索引的作用是保证邮箱不区分大小写唯一。
