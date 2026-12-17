# PostgreSQL: система накопительной статистики (pg_stat_activity)

_Источник: https://www.postgresql.org/docs/current/monitoring-stats.html — PostgreSQL Documentation, The PostgreSQL Global Development Group, лицензия PostgreSQL. Текст оригинала на английском._

## 27.2. The Cumulative Statistics System

[27.2.1. Statistics Collection Configuration](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-STATS-SETUP)

[27.2.2. Viewing Statistics](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-STATS-VIEWS)

[27.2.3. `pg_stat_activity`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-ACTIVITY-VIEW)

[27.2.4. `pg_stat_replication`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-REPLICATION-VIEW)

[27.2.5. `pg_stat_replication_slots`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-REPLICATION-SLOTS-VIEW)

[27.2.6. `pg_stat_wal_receiver`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-WAL-RECEIVER-VIEW)

[27.2.7. `pg_stat_recovery`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-RECOVERY-VIEW)

[27.2.8. `pg_stat_recovery_prefetch`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-RECOVERY-PREFETCH)

[27.2.9. `pg_stat_subscription`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-SUBSCRIPTION)

[27.2.10. `pg_stat_subscription_stats`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-SUBSCRIPTION-STATS)

[27.2.11. `pg_stat_ssl`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-SSL-VIEW)

[27.2.12. `pg_stat_gssapi`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-GSSAPI-VIEW)

[27.2.13. `pg_stat_archiver`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-ARCHIVER-VIEW)

[27.2.14. `pg_stat_io`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-IO-VIEW)

[27.2.15. `pg_stat_lock`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-LOCK-VIEW)

[27.2.16. `pg_stat_bgwriter`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-BGWRITER-VIEW)

[27.2.17. `pg_stat_checkpointer`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-CHECKPOINTER-VIEW)

[27.2.18. `pg_stat_wal`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-WAL-VIEW)

[27.2.19. `pg_stat_database`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-DATABASE-VIEW)

[27.2.20. `pg_stat_database_conflicts`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-DATABASE-CONFLICTS-VIEW)

[27.2.21. `pg_stat_all_tables`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-ALL-TABLES-VIEW)

[27.2.22. `pg_stat_autovacuum_scores`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-AUTOVACUUM-SCORES-VIEW)

[27.2.23. `pg_stat_all_indexes`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-ALL-INDEXES-VIEW)

[27.2.24. `pg_statio_all_tables`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STATIO-ALL-TABLES-VIEW)

[27.2.25. `pg_statio_all_indexes`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STATIO-ALL-INDEXES-VIEW)

[27.2.26. `pg_statio_all_sequences`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STATIO-ALL-SEQUENCES-VIEW)

[27.2.27. `pg_stat_user_functions`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-USER-FUNCTIONS-VIEW)

[27.2.28. `pg_stat_slru`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-SLRU-VIEW)

[27.2.29. Statistics Functions](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-STATS-FUNCTIONS)

PostgreSQL's *cumulative statistics system* supports collection and reporting of information about server activity. Presently, accesses to tables and indexes in both disk-block and individual-row terms are counted. The total number of rows in each table, and information about vacuum and analyze actions for each table are also counted. If enabled, calls to user-defined functions and the total time spent in each one are counted as well.

PostgreSQL also supports reporting dynamic information about exactly what is going on in the system right now, such as the exact command currently being executed by other server processes, and which other connections exist in the system. This facility is independent of the cumulative statistics system.

### 27.2.1. Statistics Collection Configuration

Since collection of statistics adds some overhead to query execution, the system can be configured to collect or not collect information. This is controlled by configuration parameters that are normally set in `postgresql.conf`. (See [Chapter 19](https://www.postgresql.org/docs/current/runtime-config.html "Chapter 19. Server Configuration") for details about setting configuration parameters.)

The parameter [track_activities](https://www.postgresql.org/docs/current/runtime-config-statistics.html#GUC-TRACK-ACTIVITIES) enables monitoring of the current command being executed by any server process.

The parameter [track_cost_delay_timing](https://www.postgresql.org/docs/current/runtime-config-statistics.html#GUC-TRACK-COST-DELAY-TIMING) enables monitoring of cost-based vacuum delay.

The parameter [track_counts](https://www.postgresql.org/docs/current/runtime-config-statistics.html#GUC-TRACK-COUNTS) controls whether cumulative statistics are collected about table and index accesses.

The parameter [track_functions](https://www.postgresql.org/docs/current/runtime-config-statistics.html#GUC-TRACK-FUNCTIONS) enables tracking of usage of user-defined functions.

The parameter [track_io_timing](https://www.postgresql.org/docs/current/runtime-config-statistics.html#GUC-TRACK-IO-TIMING) enables monitoring of block read, write, extend, and fsync times.

The parameter [track_wal_io_timing](https://www.postgresql.org/docs/current/runtime-config-statistics.html#GUC-TRACK-WAL-IO-TIMING) enables monitoring of WAL read, write and fsync times.

Normally these parameters are set in `postgresql.conf` so that they apply to all server processes, but it is possible to turn them on or off in individual sessions using the [SET](https://www.postgresql.org/docs/current/sql-set.html "SET") command. (To prevent ordinary users from hiding their activity from the administrator, only superusers are allowed to change these parameters with `SET`.)

Cumulative statistics are collected in shared memory. Every PostgreSQL process collects statistics locally, then updates the shared data at appropriate intervals. When a server, including a physical replica, shuts down cleanly, a permanent copy of the statistics data is stored in the `pg_stat` subdirectory, so that statistics can be retained across server restarts. In contrast, when starting from an unclean shutdown (e.g., after an immediate shutdown, a server crash, starting from a base backup, and point-in-time recovery), all statistics counters are reset.

### 27.2.2. Viewing Statistics

Several predefined views, listed in [Table 27.1](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-STATS-DYNAMIC-VIEWS-TABLE "Table 27.1. Dynamic Statistics Views"), are available to show the current state of the system. There are also several other views, listed in [Table 27.2](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-STATS-VIEWS-TABLE "Table 27.2. Collected Statistics Views"), available to show the accumulated statistics. Alternatively, one can build custom views using the underlying cumulative statistics functions, as discussed in [Section 27.2.29](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-STATS-FUNCTIONS "27.2.29. Statistics Functions").

When using the cumulative statistics views and functions to monitor collected data, it is important to realize that the information does not update instantaneously. Each individual server process flushes out accumulated statistics to shared memory just before going idle, but not more frequently than once per `PGSTAT_MIN_INTERVAL` milliseconds (1 second unless altered while building the server); so a query or transaction still in progress does not affect the displayed totals and the displayed information lags behind actual activity. However, current-query information collected by `track_activities` is always up-to-date.

Another important point is that when a server process is asked to display any of the accumulated statistics, accessed values are cached until the end of its current transaction in the default configuration. So the statistics will show static information as long as you continue the current transaction. Similarly, information about the current queries of all sessions is collected when any such information is first requested within a transaction, and the same information will be displayed throughout the transaction. This is a feature, not a bug, because it allows you to perform several queries on the statistics and correlate the results without worrying that the numbers are changing underneath you. When analyzing statistics interactively, or with expensive queries, the time delta between accesses to individual statistics can lead to significant skew in the cached statistics. To minimize skew, `stats_fetch_consistency` can be set to `snapshot`, at the price of increased memory usage for caching not-needed statistics data. Conversely, if it's known that statistics are only accessed once, caching accessed statistics is unnecessary and can be avoided by setting `stats_fetch_consistency` to `none`. You can invoke `pg_stat_clear_snapshot()` to discard the current transaction's statistics snapshot or cached values (if any). The next use of statistical information will (when in snapshot mode) cause a new snapshot to be built or (when in cache mode) accessed statistics to be cached.

A transaction can also see its own statistics (not yet flushed out to the shared memory statistics) in the views `pg_stat_xact_all_tables`, `pg_stat_xact_sys_tables`, `pg_stat_xact_user_tables`, and `pg_stat_xact_user_functions`. These numbers do not act as stated above; instead they update continuously throughout the transaction.

Some of the information in the dynamic statistics views shown in [Table 27.1](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-STATS-DYNAMIC-VIEWS-TABLE "Table 27.1. Dynamic Statistics Views") is security restricted. Ordinary users can only see all the information about their own sessions (sessions belonging to a role that they are a member of). In rows about other sessions, many columns will be null. Note, however, that the existence of a session and its general properties such as its sessions user and database are visible to all users. Superusers and roles with privileges of built-in role [`pg_read_all_stats`](https://www.postgresql.org/docs/current/predefined-roles.html#PREDEFINED-ROLE-PG-MONITOR) can see all the information about all sessions.

**Table 27.1. Dynamic Statistics Views**

| View Name                       | Description                                                                                                                                                                                                                                                                                           |
|---------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `pg_stat_activity`              | One row per server process, showing information related to the current activity of that process, such as state and current query. See [`pg_stat_activity`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-ACTIVITY-VIEW "27.2.3. pg_stat_activity") for details.    |
| `pg_stat_replication`           | One row per WAL sender process, showing statistics about replication to that sender's connected standby server. See [`pg_stat_replication`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-REPLICATION-VIEW "27.2.4. pg_stat_replication") for details.             |
| `pg_stat_wal_receiver`          | Only one row, showing statistics about the WAL receiver from that receiver's connected server. See [`pg_stat_wal_receiver`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-WAL-RECEIVER-VIEW "27.2.6. pg_stat_wal_receiver") for details.                           |
| `pg_stat_recovery`              | At most one row, showing statistics about the recovery state. See [`pg_stat_recovery`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-RECOVERY-VIEW "27.2.7. pg_stat_recovery") for details.                                                                        |
| `pg_stat_recovery_prefetch`     | Only one row, showing statistics about blocks prefetched during recovery. See [`pg_stat_recovery_prefetch`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-RECOVERY-PREFETCH "27.2.8. pg_stat_recovery_prefetch") for details.                                      |
| `pg_stat_subscription`          | At least one row per subscription, showing information about the subscription workers. See [`pg_stat_subscription`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-SUBSCRIPTION "27.2.9. pg_stat_subscription") for details.                                        |
| `pg_stat_ssl`                   | One row per connection (regular and replication), showing information about SSL used on this connection. See [`pg_stat_ssl`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-SSL-VIEW "27.2.11. pg_stat_ssl") for details.                                           |
| `pg_stat_gssapi`                | One row per connection (regular and replication), showing information about GSSAPI authentication and encryption used on this connection. See [`pg_stat_gssapi`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-GSSAPI-VIEW "27.2.12. pg_stat_gssapi") for details. |
| `pg_stat_progress_analyze`      | One row for each backend (including autovacuum worker processes) running `ANALYZE`, showing current progress. See [Section 27.4.1](https://www.postgresql.org/docs/current/progress-reporting.html#ANALYZE-PROGRESS-REPORTING "27.4.1. ANALYZE Progress Reporting").                                  |
| `pg_stat_progress_create_index` | One row for each backend running `CREATE INDEX` or `REINDEX`, showing current progress. See [Section 27.4.4](https://www.postgresql.org/docs/current/progress-reporting.html#CREATE-INDEX-PROGRESS-REPORTING "27.4.4. CREATE INDEX Progress Reporting").                                              |
| `pg_stat_progress_vacuum`       | One row for each backend (including autovacuum worker processes) running `VACUUM`, showing current progress. See [Section 27.4.6](https://www.postgresql.org/docs/current/progress-reporting.html#VACUUM-PROGRESS-REPORTING "27.4.6. VACUUM Progress Reporting").                                     |
| `pg_stat_progress_cluster`      | One row for each backend running `REPACK`, `CLUSTER` or `VACUUM FULL`, showing current progress. See [Section 27.4.2](https://www.postgresql.org/docs/current/progress-reporting.html#CLUSTER-PROGRESS-REPORTING "27.4.2. CLUSTER Progress Reporting").                                               |
| `pg_stat_progress_repack`       | One row for each backend running `REPACK`, `CLUSTER` or `VACUUM FULL`, showing current progress. See [Section 27.4.5](https://www.postgresql.org/docs/current/progress-reporting.html#REPACK-PROGRESS-REPORTING "27.4.5. REPACK Progress Reporting").                                                 |
| `pg_stat_progress_basebackup`   | One row for each WAL sender process streaming a base backup, showing current progress. See [Section 27.4.7](https://www.postgresql.org/docs/current/progress-reporting.html#BASEBACKUP-PROGRESS-REPORTING "27.4.7. Base Backup Progress Reporting").                                                  |
| `pg_stat_progress_copy`         | One row for each backend running `COPY`, showing current progress. See [Section 27.4.3](https://www.postgresql.org/docs/current/progress-reporting.html#COPY-PROGRESS-REPORTING "27.4.3. COPY Progress Reporting").                                                                                   |

  

**Table 27.2. Collected Statistics Views**

| View Name                     | Description                                                                                                                                                                                                                                                                                                                  |
|-------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `pg_stat_archiver`            | One row only, showing statistics about the WAL archiver process's activity. See [`pg_stat_archiver`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-ARCHIVER-VIEW "27.2.13. pg_stat_archiver") for details.                                                                                |
| `pg_stat_bgwriter`            | One row only, showing statistics about the background writer process's activity. See [`pg_stat_bgwriter`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-BGWRITER-VIEW "27.2.16. pg_stat_bgwriter") for details.                                                                           |
| `pg_stat_checkpointer`        | One row only, showing statistics about the checkpointer process's activity. See [`pg_stat_checkpointer`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-CHECKPOINTER-VIEW "27.2.17. pg_stat_checkpointer") for details.                                                                    |
| `pg_stat_database`            | One row per database, showing database-wide statistics. See [`pg_stat_database`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-DATABASE-VIEW "27.2.19. pg_stat_database") for details.                                                                                                    |
| `pg_stat_database_conflicts`  | One row per database, showing database-wide statistics about query cancels due to conflict with recovery on standby servers. See [`pg_stat_database_conflicts`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-DATABASE-CONFLICTS-VIEW "27.2.20. pg_stat_database_conflicts") for details. |
| `pg_stat_io`                  | One row for each combination of backend type, context, and target object containing cluster-wide I/O statistics. See [`pg_stat_io`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-IO-VIEW "27.2.14. pg_stat_io") for details.                                                             |
| `pg_stat_lock`                | One row for each lock type, containing cluster-wide locks statistics. See [`pg_stat_lock`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-LOCK-VIEW "27.2.15. pg_stat_lock") for details.                                                                                                  |
| `pg_stat_replication_slots`   | One row per replication slot, showing statistics about the replication slot's usage. See [`pg_stat_replication_slots`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-REPLICATION-SLOTS-VIEW "27.2.5. pg_stat_replication_slots") for details.                                             |
| `pg_stat_slru`                | One row per SLRU, showing statistics of operations. See [`pg_stat_slru`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-SLRU-VIEW "27.2.28. pg_stat_slru") for details.                                                                                                                    |
| `pg_stat_subscription_stats`  | One row per subscription, showing statistics about errors and conflicts. See [`pg_stat_subscription_stats`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-SUBSCRIPTION-STATS "27.2.10. pg_stat_subscription_stats") for details.                                                          |
| `pg_stat_wal`                 | One row only, showing statistics about WAL activity. See [`pg_stat_wal`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-WAL-VIEW "27.2.18. pg_stat_wal") for details.                                                                                                                      |
| `pg_stat_all_tables`          | One row for each table in the current database, showing statistics about accesses to that specific table. See [`pg_stat_all_tables`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-ALL-TABLES-VIEW "27.2.21. pg_stat_all_tables") for details.                                            |
| `pg_stat_sys_tables`          | Same as `pg_stat_all_tables`, except that only system tables are shown.                                                                                                                                                                                                                                                      |
| `pg_stat_user_tables`         | Same as `pg_stat_all_tables`, except that only user tables are shown.                                                                                                                                                                                                                                                        |
| `pg_stat_xact_all_tables`     | Similar to `pg_stat_all_tables`, but counts actions taken so far within the current transaction (which are *not* yet included in `pg_stat_all_tables` and related views). The columns for numbers of live and dead rows and vacuum and analyze actions are not present in this view.                                         |
| `pg_stat_xact_sys_tables`     | Same as `pg_stat_xact_all_tables`, except that only system tables are shown.                                                                                                                                                                                                                                                 |
| `pg_stat_xact_user_tables`    | Same as `pg_stat_xact_all_tables`, except that only user tables are shown.                                                                                                                                                                                                                                                   |
| `pg_stat_autovacuum_scores`   | One row for each table in the current database, showing the current autovacuum scores for that specific table. See [`pg_stat_autovacuum_scores`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-AUTOVACUUM-SCORES-VIEW "27.2.22. pg_stat_autovacuum_scores") for details.                  |
| `pg_stat_all_indexes`         | One row for each index in the current database, showing statistics about accesses to that specific index. See [`pg_stat_all_indexes`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-ALL-INDEXES-VIEW "27.2.23. pg_stat_all_indexes") for details.                                         |
| `pg_stat_sys_indexes`         | Same as `pg_stat_all_indexes`, except that only indexes on system tables are shown.                                                                                                                                                                                                                                          |
| `pg_stat_user_indexes`        | Same as `pg_stat_all_indexes`, except that only indexes on user tables are shown.                                                                                                                                                                                                                                            |
| `pg_stat_user_functions`      | One row for each tracked function, showing statistics about executions of that function. See [`pg_stat_user_functions`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-USER-FUNCTIONS-VIEW "27.2.27. pg_stat_user_functions") for details.                                                 |
| `pg_stat_xact_user_functions` | Similar to `pg_stat_user_functions`, but counts only calls during the current transaction (which are *not* yet included in `pg_stat_user_functions`).                                                                                                                                                                        |
| `pg_statio_all_tables`        | One row for each table in the current database, showing statistics about I/O on that specific table. See [`pg_statio_all_tables`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STATIO-ALL-TABLES-VIEW "27.2.24. pg_statio_all_tables") for details.                                           |
| `pg_statio_sys_tables`        | Same as `pg_statio_all_tables`, except that only system tables are shown.                                                                                                                                                                                                                                                    |
| `pg_statio_user_tables`       | Same as `pg_statio_all_tables`, except that only user tables are shown.                                                                                                                                                                                                                                                      |
| `pg_statio_all_indexes`       | One row for each index in the current database, showing statistics about I/O on that specific index. See [`pg_statio_all_indexes`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STATIO-ALL-INDEXES-VIEW "27.2.25. pg_statio_all_indexes") for details.                                        |
| `pg_statio_sys_indexes`       | Same as `pg_statio_all_indexes`, except that only indexes on system tables are shown.                                                                                                                                                                                                                                        |
| `pg_statio_user_indexes`      | Same as `pg_statio_all_indexes`, except that only indexes on user tables are shown.                                                                                                                                                                                                                                          |
| `pg_statio_all_sequences`     | One row for each sequence in the current database, showing statistics about I/O on that specific sequence. See [`pg_statio_all_sequences`](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STATIO-ALL-SEQUENCES-VIEW "27.2.26. pg_statio_all_sequences") for details.                            |
| `pg_statio_sys_sequences`     | Same as `pg_statio_all_sequences`, except that only system sequences are shown. (Presently, no system sequences are defined, so this view is always empty.)                                                                                                                                                                  |
| `pg_statio_user_sequences`    | Same as `pg_statio_all_sequences`, except that only user sequences are shown.                                                                                                                                                                                                                                                |

  

The per-index statistics are particularly useful to determine which indexes are being used and how effective they are.

The `pg_stat_io` and `pg_statio_` set of views are useful for determining the effectiveness of the buffer cache. They can be used to calculate a cache hit ratio. Note that while PostgreSQL's I/O statistics capture most instances in which the kernel was invoked in order to perform I/O, they do not differentiate between data which had to be fetched from disk and that which already resided in the kernel page cache. Users are advised to use the PostgreSQL statistics views in combination with operating system utilities for a more complete picture of their database's I/O performance.

### 27.2.3. `pg_stat_activity`

The `pg_stat_activity` view will have one row per server process, showing information related to the current activity of that process.

**Table 27.3. `pg_stat_activity` View**

[TABLE]

  

### Note

The `wait_event` and `state` columns are independent. If a backend is in the `active` state, it may or may not be `waiting` on some event. If the state is `active` and `wait_event` is non-null, it means that a query is being executed, but is being blocked somewhere in the system. To keep the reporting overhead low, the system does not attempt to synchronize different aspects of activity data for a backend. As a result, ephemeral discrepancies may exist between the view's columns.

**Table 27.4. Wait Event Types**

| Wait Event Type  | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
|------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `Activity`       | The server process is idle. This event type indicates a process waiting for activity in its main processing loop. `wait_event` will identify the specific wait point; see [Table 27.5](https://www.postgresql.org/docs/current/monitoring-stats.html#WAIT-EVENT-ACTIVITY-TABLE "Table 27.5. Wait Events of Type Activity").                                                                                                                                                                              |
| `Buffer`         | The server process is waiting for access to a data buffer. See [Table 27.6](https://www.postgresql.org/docs/current/monitoring-stats.html#WAIT-EVENT-BUFFER-TABLE "Table 27.6. Wait Events of Type Buffer").                                                                                                                                                                                                                                                                                             |
| `Client`         | The server process is waiting for activity on a socket connected to a user application. Thus, the server expects something to happen that is independent of its internal processes. `wait_event` will identify the specific wait point; see [Table 27.7](https://www.postgresql.org/docs/current/monitoring-stats.html#WAIT-EVENT-CLIENT-TABLE "Table 27.7. Wait Events of Type Client").                                                                                                                |
| `Extension`      | The server process is waiting for some condition defined by an extension module. See [Table 27.8](https://www.postgresql.org/docs/current/monitoring-stats.html#WAIT-EVENT-EXTENSION-TABLE "Table 27.8. Wait Events of Type Extension").                                                                                                                                                                                                                                                                 |
| `InjectionPoint` | The server process is waiting for an injection point to reach an outcome defined in a test. See [Section 36.10.14](https://www.postgresql.org/docs/current/xfunc-c.html#XFUNC-ADDIN-INJECTION-POINTS "36.10.14. Injection Points") for more details. This type has no predefined wait points.                                                                                                                                                                                                            |
| `IO`             | The server process is waiting for an I/O operation to complete. `wait_event` will identify the specific wait point; see [Table 27.9](https://www.postgresql.org/docs/current/monitoring-stats.html#WAIT-EVENT-IO-TABLE "Table 27.9. Wait Events of Type Io").                                                                                                                                                                                                                                            |
| `IPC`            | The server process is waiting for some interaction with another server process. `wait_event` will identify the specific wait point; see [Table 27.10](https://www.postgresql.org/docs/current/monitoring-stats.html#WAIT-EVENT-IPC-TABLE "Table 27.10. Wait Events of Type Ipc").                                                                                                                                                                                                                        |
| `Lock`           | The server process is waiting for a heavyweight lock. Heavyweight locks, also known as lock manager locks or simply locks, primarily protect SQL-visible objects such as tables. However, they are also used to ensure mutual exclusion for certain internal operations such as relation extension. `wait_event` will identify the type of lock awaited; see [Table 27.11](https://www.postgresql.org/docs/current/monitoring-stats.html#WAIT-EVENT-LOCK-TABLE "Table 27.11. Wait Events of Type Lock"). |
| `LWLock`         | The server process is waiting for a lightweight lock. Most such locks protect a particular data structure in shared memory. `wait_event` will contain a name identifying the purpose of the lightweight lock. (Some locks have specific names; others are part of a group of locks each with a similar purpose.) See [Table 27.12](https://www.postgresql.org/docs/current/monitoring-stats.html#WAIT-EVENT-LWLOCK-TABLE "Table 27.12. Wait Events of Type Lwlock").                                     |
| `Timeout`        | The server process is waiting for a timeout to expire. `wait_event` will identify the specific wait point; see [Table 27.13](https://www.postgresql.org/docs/current/monitoring-stats.html#WAIT-EVENT-TIMEOUT-TABLE "Table 27.13. Wait Events of Type Timeout").                                                                                                                                                                                                                                         |

  

**Table 27.5. Wait Events of Type `Activity`**

| `Activity` Wait Event         | Description                                                                           |
|-------------------------------|---------------------------------------------------------------------------------------|
| `ArchiverMain`                | Waiting in main loop of archiver process.                                             |
| `AutovacuumMain`              | Waiting in main loop of autovacuum launcher process.                                  |
| `BgwriterHibernate`           | Waiting in background writer process, hibernating.                                    |
| `BgwriterMain`                | Waiting in main loop of background writer process.                                    |
| `CheckpointerMain`            | Waiting in main loop of checkpointer process.                                         |
| `CheckpointerShutdown`        | Waiting for checkpointer process to be terminated.                                    |
| `IoWorkerMain`                | Waiting in main loop of IO Worker process.                                            |
| `LogicalApplyMain`            | Waiting in main loop of logical replication apply process.                            |
| `LogicalLauncherMain`         | Waiting in main loop of logical replication launcher process.                         |
| `LogicalParallelApplyMain`    | Waiting in main loop of logical replication parallel apply process.                   |
| `RecoveryWalStream`           | Waiting in main loop of startup process for WAL to arrive, during streaming recovery. |
| `ReplicationSlotsyncMain`     | Waiting in main loop of slot synchronization.                                         |
| `ReplicationSlotsyncShutdown` | Waiting for slot sync worker to shut down.                                            |
| `SysloggerMain`               | Waiting in main loop of syslogger process.                                            |
| `WalReceiverMain`             | Waiting in main loop of WAL receiver process.                                         |
| `WalSenderMain`               | Waiting in main loop of WAL sender process.                                           |
| `WalSummarizerWal`            | Waiting in WAL summarizer for more WAL to be generated.                               |
| `WalWriterMain`               | Waiting in main loop of WAL writer process.                                           |

  

**Table 27.6. Wait Events of Type `Buffer`**

| `Buffer` Wait Event    | Description                                                                                                                                                                  |
|------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `BufferCleanup`        | Waiting to acquire an exclusive pin on a buffer. Buffer pin waits can be protracted if another process holds an open cursor that last read data from the buffer in question. |
| `BufferExclusive`      | Waiting to acquire an exclusive lock on a buffer.                                                                                                                            |
| `BufferShared`         | Waiting to acquire a shared lock on a buffer.                                                                                                                                |
| `BufferShareExclusive` | Waiting to acquire a share exclusive lock on a buffer.                                                                                                                       |

  

**Table 27.7. Wait Events of Type `Client`**

| `Client` Wait Event          | Description                                                                               |
|------------------------------|-------------------------------------------------------------------------------------------|
| `ClientRead`                 | Waiting to read data from the client.                                                     |
| `ClientWrite`                | Waiting to write data to the client.                                                      |
| `GssOpenServer`              | Waiting to read data from the client while establishing a GSSAPI session.                 |
| `LibpqwalreceiverConnect`    | Waiting in WAL receiver to establish connection to remote server.                         |
| `LibpqwalreceiverReceive`    | Waiting in WAL receiver to receive data from remote server.                               |
| `SslOpenServer`              | Waiting for SSL while attempting connection.                                              |
| `WaitForStandbyConfirmation` | Waiting for WAL to be received and flushed by the physical standby.                       |
| `WalSenderWaitForWal`        | Waiting for WAL to be flushed in WAL sender process.                                      |
| `WalSenderWriteData`         | Waiting for any activity when processing replies from WAL receiver in WAL sender process. |

  

**Table 27.8. Wait Events of Type `Extension`**

| `Extension` Wait Event | Description              |
|------------------------|--------------------------|
| `Extension`            | Waiting in an extension. |

  

**Table 27.9. Wait Events of Type `Io`**

| `IO` Wait Event                | Description                                                                                        |
|--------------------------------|----------------------------------------------------------------------------------------------------|
| `AioIoCompletion`              | Waiting for another process to complete IO.                                                        |
| `AioIoUringExecution`          | Waiting for IO execution via io_uring.                                                             |
| `AioIoUringSubmit`             | Waiting for IO submission via io_uring.                                                            |
| `BasebackupRead`               | Waiting for base backup to read from a file.                                                       |
| `BasebackupSync`               | Waiting for data written by a base backup to reach durable storage.                                |
| `BasebackupWrite`              | Waiting for base backup to write to a file.                                                        |
| `BuffileRead`                  | Waiting for a read from a buffered file.                                                           |
| `BuffileTruncate`              | Waiting for a buffered file to be truncated.                                                       |
| `BuffileWrite`                 | Waiting for a write to a buffered file.                                                            |
| `ControlFileRead`              | Waiting for a read from the `pg_control` file.                                                     |
| `ControlFileSync`              | Waiting for the `pg_control` file to reach durable storage.                                        |
| `ControlFileSyncUpdate`        | Waiting for an update to the `pg_control` file to reach durable storage.                           |
| `ControlFileWrite`             | Waiting for a write to the `pg_control` file.                                                      |
| `ControlFileWriteUpdate`       | Waiting for a write to update the `pg_control` file.                                               |
| `CopyFileCopy`                 | Waiting for a file copy operation.                                                                 |
| `CopyFileRead`                 | Waiting for a read during a file copy operation.                                                   |
| `CopyFileWrite`                | Waiting for a write during a file copy operation.                                                  |
| `CopyFromRead`                 | Waiting to read data from a pipe, a file or a program during COPY FROM.                            |
| `CopyToWrite`                  | Waiting to write data to a pipe, a file or a program during COPY TO.                               |
| `DataFileExtend`               | Waiting for a relation data file to be extended.                                                   |
| `DataFileFlush`                | Waiting for a relation data file to reach durable storage.                                         |
| `DataFileImmediateSync`        | Waiting for an immediate synchronization of a relation data file to durable storage.               |
| `DataFilePrefetch`             | Waiting for an asynchronous prefetch from a relation data file.                                    |
| `DataFileRead`                 | Waiting for a read from a relation data file.                                                      |
| `DataFileSync`                 | Waiting for changes to a relation data file to reach durable storage.                              |
| `DataFileTruncate`             | Waiting for a relation data file to be truncated.                                                  |
| `DataFileWrite`                | Waiting for a write to a relation data file.                                                       |
| `DsmAllocate`                  | Waiting for a dynamic shared memory segment to be allocated.                                       |
| `DsmFillZeroWrite`             | Waiting to fill a dynamic shared memory backing file with zeroes.                                  |
| `LockFileAddtodatadirRead`     | Waiting for a read while adding a line to the data directory lock file.                            |
| `LockFileAddtodatadirSync`     | Waiting for data to reach durable storage while adding a line to the data directory lock file.     |
| `LockFileAddtodatadirWrite`    | Waiting for a write while adding a line to the data directory lock file.                           |
| `LockFileCreateRead`           | Waiting to read while creating the data directory lock file.                                       |
| `LockFileCreateSync`           | Waiting for data to reach durable storage while creating the data directory lock file.             |
| `LockFileCreateWrite`          | Waiting for a write while creating the data directory lock file.                                   |
| `LockFileRecheckdatadirRead`   | Waiting for a read during recheck of the data directory lock file.                                 |
| `LogicalRewriteCheckpointSync` | Waiting for logical rewrite mappings to reach durable storage during a checkpoint.                 |
| `LogicalRewriteMappingSync`    | Waiting for mapping data to reach durable storage during a logical rewrite.                        |
| `LogicalRewriteMappingWrite`   | Waiting for a write of mapping data during a logical rewrite.                                      |
| `LogicalRewriteSync`           | Waiting for logical rewrite mappings to reach durable storage.                                     |
| `LogicalRewriteTruncate`       | Waiting for truncate of mapping data during a logical rewrite.                                     |
| `LogicalRewriteWrite`          | Waiting for a write of logical rewrite mappings.                                                   |
| `RelationMapRead`              | Waiting for a read of the relation map file.                                                       |
| `RelationMapReplace`           | Waiting for durable replacement of a relation map file.                                            |
| `RelationMapWrite`             | Waiting for a write to the relation map file.                                                      |
| `ReorderBufferRead`            | Waiting for a read during reorder buffer management.                                               |
| `ReorderBufferWrite`           | Waiting for a write during reorder buffer management.                                              |
| `ReorderLogicalMappingRead`    | Waiting for a read of a logical mapping during reorder buffer management.                          |
| `ReplicationSlotRead`          | Waiting for a read from a replication slot control file.                                           |
| `ReplicationSlotRestoreSync`   | Waiting for a replication slot control file to reach durable storage while restoring it to memory. |
| `ReplicationSlotSync`          | Waiting for a replication slot control file to reach durable storage.                              |
| `ReplicationSlotWrite`         | Waiting for a write to a replication slot control file.                                            |
| `SlruFlushSync`                | Waiting for SLRU data to reach durable storage during a checkpoint or database shutdown.           |
| `SlruRead`                     | Waiting for a read of an SLRU page.                                                                |
| `SlruSync`                     | Waiting for SLRU data to reach durable storage following a page write.                             |
| `SlruWrite`                    | Waiting for a write of an SLRU page.                                                               |
| `SnapbuildRead`                | Waiting for a read of a serialized historical catalog snapshot.                                    |
| `SnapbuildSync`                | Waiting for a serialized historical catalog snapshot to reach durable storage.                     |
| `SnapbuildWrite`               | Waiting for a write of a serialized historical catalog snapshot.                                   |
| `TimelineHistoryFileSync`      | Waiting for a timeline history file received via streaming replication to reach durable storage.   |
| `TimelineHistoryFileWrite`     | Waiting for a write of a timeline history file received via streaming replication.                 |
| `TimelineHistoryRead`          | Waiting for a read of a timeline history file.                                                     |
| `TimelineHistorySync`          | Waiting for a newly created timeline history file to reach durable storage.                        |
| `TimelineHistoryWrite`         | Waiting for a write of a newly created timeline history file.                                      |
| `TwophaseFileRead`             | Waiting for a read of a two phase state file.                                                      |
| `TwophaseFileSync`             | Waiting for a two phase state file to reach durable storage.                                       |
| `TwophaseFileWrite`            | Waiting for a write of a two phase state file.                                                     |
| `VersionFileSync`              | Waiting for the version file to reach durable storage while creating a database.                   |
| `VersionFileWrite`             | Waiting for the version file to be written while creating a database.                              |
| `WalsenderTimelineHistoryRead` | Waiting for a read from a timeline history file during a walsender timeline command.               |
| `WalBootstrapSync`             | Waiting for WAL to reach durable storage during bootstrapping.                                     |
| `WalBootstrapWrite`            | Waiting for a write of a WAL page during bootstrapping.                                            |
| `WalCopyRead`                  | Waiting for a read when creating a new WAL segment by copying an existing one.                     |
| `WalCopySync`                  | Waiting for a new WAL segment created by copying an existing one to reach durable storage.         |
| `WalCopyWrite`                 | Waiting for a write when creating a new WAL segment by copying an existing one.                    |
| `WalInitSync`                  | Waiting for a newly initialized WAL file to reach durable storage.                                 |
| `WalInitWrite`                 | Waiting for a write while initializing a new WAL file.                                             |
| `WalRead`                      | Waiting for a read from a WAL file.                                                                |
| `WalSummaryRead`               | Waiting for a read from a WAL summary file.                                                        |
| `WalSummaryWrite`              | Waiting for a write to a WAL summary file.                                                         |
| `WalSync`                      | Waiting for a WAL file to reach durable storage.                                                   |
| `WalSyncMethodAssign`          | Waiting for data to reach durable storage while assigning a new WAL sync method.                   |
| `WalWrite`                     | Waiting for a write to a WAL file.                                                                 |

  

**Table 27.10. Wait Events of Type `Ipc`**

| `IPC` Wait Event                  | Description                                                                                                                                     |
|-----------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------|
| `AppendReady`                     | Waiting for subplan nodes of an `Append` plan node to be ready.                                                                                 |
| `ArchiveCleanupCommand`           | Waiting for [archive_cleanup_command](https://www.postgresql.org/docs/current/runtime-config-wal.html#GUC-ARCHIVE-CLEANUP-COMMAND) to complete. |
| `ArchiveCommand`                  | Waiting for [archive_command](https://www.postgresql.org/docs/current/runtime-config-wal.html#GUC-ARCHIVE-COMMAND) to complete.                 |
| `BackendTermination`              | Waiting for the termination of another backend.                                                                                                 |
| `BackupWaitWalArchive`            | Waiting for WAL files required for a backup to be successfully archived.                                                                        |
| `BgworkerShutdown`                | Waiting for background worker to shut down.                                                                                                     |
| `BgworkerStartup`                 | Waiting for background worker to start up.                                                                                                      |
| `BtreePage`                       | Waiting for the page number needed to continue a parallel B-tree scan to become available.                                                      |
| `BufferIo`                        | Waiting for buffer I/O to complete.                                                                                                             |
| `CheckpointDelayComplete`         | Waiting for a backend that blocks a checkpoint from completing.                                                                                 |
| `CheckpointDelayStart`            | Waiting for a backend that blocks a checkpoint from starting.                                                                                   |
| `CheckpointDone`                  | Waiting for a checkpoint to complete.                                                                                                           |
| `CheckpointStart`                 | Waiting for a checkpoint to start.                                                                                                              |
| `ExecuteGather`                   | Waiting for activity from a child process while executing a `Gather` plan node.                                                                 |
| `HashBatchAllocate`               | Waiting for an elected Parallel Hash participant to allocate a hash table.                                                                      |
| `HashBatchElect`                  | Waiting to elect a Parallel Hash participant to allocate a hash table.                                                                          |
| `HashBatchLoad`                   | Waiting for other Parallel Hash participants to finish loading a hash table.                                                                    |
| `HashBuildAllocate`               | Waiting for an elected Parallel Hash participant to allocate the initial hash table.                                                            |
| `HashBuildElect`                  | Waiting to elect a Parallel Hash participant to allocate the initial hash table.                                                                |
| `HashBuildHashInner`              | Waiting for other Parallel Hash participants to finish hashing the inner relation.                                                              |
| `HashBuildHashOuter`              | Waiting for other Parallel Hash participants to finish partitioning the outer relation.                                                         |
| `HashGrowBatchesDecide`           | Waiting to elect a Parallel Hash participant to decide on future batch growth.                                                                  |
| `HashGrowBatchesElect`            | Waiting to elect a Parallel Hash participant to allocate more batches.                                                                          |
| `HashGrowBatchesFinish`           | Waiting for an elected Parallel Hash participant to decide on future batch growth.                                                              |
| `HashGrowBatchesReallocate`       | Waiting for an elected Parallel Hash participant to allocate more batches.                                                                      |
| `HashGrowBatchesRepartition`      | Waiting for other Parallel Hash participants to finish repartitioning.                                                                          |
| `HashGrowBucketsElect`            | Waiting to elect a Parallel Hash participant to allocate more buckets.                                                                          |
| `HashGrowBucketsReallocate`       | Waiting for an elected Parallel Hash participant to finish allocating more buckets.                                                             |
| `HashGrowBucketsReinsert`         | Waiting for other Parallel Hash participants to finish inserting tuples into new buckets.                                                       |
| `LogicalApplySendData`            | Waiting for a logical replication leader apply process to send data to a parallel apply process.                                                |
| `LogicalParallelApplyStateChange` | Waiting for a logical replication parallel apply process to change state.                                                                       |
| `LogicalSyncData`                 | Waiting for a logical replication remote server to send data for initial table synchronization.                                                 |
| `LogicalSyncStateChange`          | Waiting for a logical replication remote server to change state.                                                                                |
| `MessageQueueInternal`            | Waiting for another process to be attached to a shared message queue.                                                                           |
| `MessageQueuePutMessage`          | Waiting to write a protocol message to a shared message queue.                                                                                  |
| `MessageQueueReceive`             | Waiting to receive bytes from a shared message queue.                                                                                           |
| `MessageQueueSend`                | Waiting to send bytes to a shared message queue.                                                                                                |
| `MultixactCreation`               | Waiting for a multixact creation to complete.                                                                                                   |
| `ParallelBitmapScan`              | Waiting for parallel bitmap scan to become initialized.                                                                                         |
| `ParallelCreateIndexScan`         | Waiting for parallel `CREATE INDEX` workers to finish heap scan.                                                                                |
| `ParallelFinish`                  | Waiting for parallel workers to finish computing.                                                                                               |
| `ProcarrayGroupUpdate`            | Waiting for the group leader to clear the transaction ID at transaction end.                                                                    |
| `ProcSignalBarrier`               | Waiting for a barrier event to be processed by all backends.                                                                                    |
| `Promote`                         | Waiting for standby promotion.                                                                                                                  |
| `RecoveryConflictSnapshot`        | Waiting for recovery conflict resolution for a vacuum cleanup.                                                                                  |
| `RecoveryConflictTablespace`      | Waiting for recovery conflict resolution for dropping a tablespace.                                                                             |
| `RecoveryEndCommand`              | Waiting for [recovery_end_command](https://www.postgresql.org/docs/current/runtime-config-wal.html#GUC-RECOVERY-END-COMMAND) to complete.       |
| `RecoveryPause`                   | Waiting for recovery to be resumed.                                                                                                             |
| `RepackWorkerExport`              | Waiting for decoding worker to export a new output file.                                                                                        |
| `ReplicationOriginDrop`           | Waiting for a replication origin to become inactive so it can be dropped.                                                                       |
| `ReplicationSlotDrop`             | Waiting for a replication slot to become inactive so it can be dropped.                                                                         |
| `RestoreCommand`                  | Waiting for [restore_command](https://www.postgresql.org/docs/current/runtime-config-wal.html#GUC-RESTORE-COMMAND) to complete.                 |
| `SafeSnapshot`                    | Waiting to obtain a valid snapshot for a `READ ONLY DEFERRABLE` transaction.                                                                    |
| `SyncRep`                         | Waiting for confirmation from a remote server during synchronous replication.                                                                   |
| `WaitForWalFlush`                 | Waiting for WAL flush to reach a target LSN on a primary or standby.                                                                            |
| `WaitForWalReplay`                | Waiting for WAL replay to reach a target LSN on a standby.                                                                                      |
| `WaitForWalWrite`                 | Waiting for WAL write to reach a target LSN on a standby.                                                                                       |
| `WalReceiverExit`                 | Waiting for the WAL receiver to exit.                                                                                                           |
| `WalReceiverUpstreamCatchup`      | Waiting for upstream server WAL flush position to catch up to requested start point.                                                            |
| `WalReceiverWaitStart`            | Waiting for startup process to send initial data for streaming replication.                                                                     |
| `WalSummaryReady`                 | Waiting for a new WAL summary to be generated.                                                                                                  |
| `XactGroupUpdate`                 | Waiting for the group leader to update transaction status at transaction end.                                                                   |

  

**Table 27.11. Wait Events of Type `Lock`**

| `Lock` Wait Event  | Description                                                                                                                                                             |
|--------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `advisory`         | Waiting to acquire an advisory user lock.                                                                                                                               |
| `applytransaction` | Waiting to acquire a lock on a remote transaction being applied by a logical replication subscriber.                                                                    |
| `extend`           | Waiting to extend a relation.                                                                                                                                           |
| `frozenid`         | Waiting to update `pg_database`.`datfrozenxid` and `pg_database`.`datminmxid`.                                                                                          |
| `object`           | Waiting to acquire a lock on a non-relation database object.                                                                                                            |
| `page`             | Waiting to acquire a lock on a page of a relation.                                                                                                                      |
| `relation`         | Waiting to acquire a lock on a relation.                                                                                                                                |
| `spectoken`        | Waiting to acquire a speculative insertion lock.                                                                                                                        |
| `transactionid`    | Waiting for a transaction to finish.                                                                                                                                    |
| `tuple`            | Waiting to acquire a lock on a tuple.                                                                                                                                   |
| `userlock`         | Waiting to acquire a user lock.                                                                                                                                         |
| `virtualxid`       | Waiting to acquire a virtual transaction ID lock; see [Section 67.1](https://www.postgresql.org/docs/current/transaction-id.html "67.1. Transactions and Identifiers"). |

  

**Table 27.12. Wait Events of Type `Lwlock`**

| `LWLock` Wait Event          | Description                                                                                                                   |
|------------------------------|-------------------------------------------------------------------------------------------------------------------------------|
| `AddinShmemInit`             | Waiting to manage an extension's space allocation in shared memory.                                                           |
| `AioUringCompletion`         | Waiting for another process to complete IO via io_uring.                                                                      |
| `AioWorkerControl`           | Waiting to update AIO worker information.                                                                                     |
| `AioWorkerSubmissionQueue`   | Waiting to access AIO worker submission queue.                                                                                |
| `AutoFile`                   | Waiting to update the `postgresql.auto.conf` file.                                                                            |
| `Autovacuum`                 | Waiting to read or update the current state of autovacuum workers.                                                            |
| `AutovacuumSchedule`         | Waiting to ensure that a table selected for autovacuum still needs vacuuming.                                                 |
| `BackgroundWorker`           | Waiting to read or update background worker state.                                                                            |
| `BtreeVacuum`                | Waiting to read or update vacuum-related information for a B-tree index.                                                      |
| `BufferMapping`              | Waiting to associate a data block with a buffer in the buffer pool.                                                           |
| `CheckpointerComm`           | Waiting to manage fsync requests.                                                                                             |
| `CommitTs`                   | Waiting to read or update the last value set for a transaction commit timestamp.                                              |
| `CommitTsBuffer`             | Waiting for I/O on a commit timestamp SLRU buffer.                                                                            |
| `CommitTsSLRU`               | Waiting to access the commit timestamp SLRU cache.                                                                            |
| `ControlFile`                | Waiting to read or update the `pg_control` file or create a new WAL file.                                                     |
| `DSMRegistry`                | Waiting to read or update the dynamic shared memory registry.                                                                 |
| `DSMRegistryDSA`             | Waiting to access dynamic shared memory registry's dynamic shared memory allocator.                                           |
| `DSMRegistryHash`            | Waiting to access dynamic shared memory registry's shared hash table.                                                         |
| `DynamicSharedMemoryControl` | Waiting to read or update dynamic shared memory allocation information.                                                       |
| `InjectionPoint`             | Waiting to read or update information related to injection points.                                                            |
| `LockFastPath`               | Waiting to read or update a process' fast-path lock information.                                                              |
| `LockManager`                | Waiting to read or update information about “heavyweight” locks.                                                              |
| `LogicalDecodingControl`     | Waiting to read or update logical decoding status information.                                                                |
| `LogicalRepLauncherDSA`      | Waiting to access logical replication launcher's dynamic shared memory allocator.                                             |
| `LogicalRepLauncherHash`     | Waiting to access logical replication launcher's shared hash table.                                                           |
| `LogicalRepWorker`           | Waiting to read or update the state of logical replication workers.                                                           |
| `MultiXactGen`               | Waiting to read or update shared multixact state.                                                                             |
| `MultiXactMemberBuffer`      | Waiting for I/O on a multixact member SLRU buffer.                                                                            |
| `MultiXactMemberSLRU`        | Waiting to access the multixact member SLRU cache.                                                                            |
| `MultiXactOffsetBuffer`      | Waiting for I/O on a multixact offset SLRU buffer.                                                                            |
| `MultiXactOffsetSLRU`        | Waiting to access the multixact offset SLRU cache.                                                                            |
| `MultiXactTruncation`        | Waiting to read or truncate multixact information.                                                                            |
| `NotifyBuffer`               | Waiting for I/O on a `NOTIFY` message SLRU buffer.                                                                            |
| `NotifyChannelHash`          | Waiting to access the `NOTIFY` channel hash table.                                                                            |
| `NotifyQueue`                | Waiting to read or update `NOTIFY` messages.                                                                                  |
| `NotifyQueueTail`            | Waiting to update limit on `NOTIFY` message storage.                                                                          |
| `NotifySLRU`                 | Waiting to access the `NOTIFY` message SLRU cache.                                                                            |
| `OidGen`                     | Waiting to allocate a new OID.                                                                                                |
| `ParallelAppend`             | Waiting to choose the next subplan during Parallel Append plan execution.                                                     |
| `ParallelBtreeScan`          | Waiting to synchronize workers during Parallel B-tree scan plan execution.                                                    |
| `ParallelHashJoin`           | Waiting to synchronize workers during Parallel Hash Join plan execution.                                                      |
| `ParallelQueryDSA`           | Waiting for parallel query dynamic shared memory allocation.                                                                  |
| `ParallelVacuumDSA`          | Waiting for parallel vacuum dynamic shared memory allocation.                                                                 |
| `PerSessionDSA`              | Waiting for parallel query dynamic shared memory allocation.                                                                  |
| `PerSessionRecordType`       | Waiting to access a parallel query's information about composite types.                                                       |
| `PerSessionRecordTypmod`     | Waiting to access a parallel query's information about type modifiers that identify anonymous record types.                   |
| `PerXactPredicateList`       | Waiting to access the list of predicate locks held by the current serializable transaction during a parallel query.           |
| `PgStatsData`                | Waiting for shared memory stats data access.                                                                                  |
| `PgStatsDSA`                 | Waiting for stats dynamic shared memory allocator access.                                                                     |
| `PgStatsHash`                | Waiting for stats shared memory hash table access.                                                                            |
| `PredicateLockManager`       | Waiting to access predicate lock information used by serializable transactions.                                               |
| `ProcArray`                  | Waiting to access the shared per-process data structures (typically, to get a snapshot or report a session's transaction ID). |
| `RelationMapping`            | Waiting to read or update a `pg_filenode.map` file (used to track the filenode assignments of certain system catalogs).       |
| `RelCacheInit`               | Waiting to read or update a `pg_internal.init` relation cache initialization file.                                            |
| `ReplicationOrigin`          | Waiting to create, drop or use a replication origin.                                                                          |
| `ReplicationOriginState`     | Waiting to read or update the progress of one replication origin.                                                             |
| `ReplicationSlotAllocation`  | Waiting to allocate or free a replication slot.                                                                               |
| `ReplicationSlotControl`     | Waiting to read or update replication slot state.                                                                             |
| `ReplicationSlotIO`          | Waiting for I/O on a replication slot.                                                                                        |
| `SerialBuffer`               | Waiting for I/O on a serializable transaction conflict SLRU buffer.                                                           |
| `SerialControl`              | Waiting to read or update shared `pg_serial` state.                                                                           |
| `SerializableFinishedList`   | Waiting to access the list of finished serializable transactions.                                                             |
| `SerializablePredicateList`  | Waiting to access the list of predicate locks held by serializable transactions.                                              |
| `SerializableXactHash`       | Waiting to read or update information about serializable transactions.                                                        |
| `SerialSLRU`                 | Waiting to access the serializable transaction conflict SLRU cache.                                                           |
| `SharedTidBitmap`            | Waiting to access a shared TID bitmap during a parallel bitmap index scan.                                                    |
| `SharedTupleStore`           | Waiting to access a shared tuple store during parallel query.                                                                 |
| `ShmemIndex`                 | Waiting to find or allocate space in shared memory.                                                                           |
| `SInvalRead`                 | Waiting to retrieve messages from the shared catalog invalidation queue.                                                      |
| `SInvalWrite`                | Waiting to add a message to the shared catalog invalidation queue.                                                            |
| `SubtransBuffer`             | Waiting for I/O on a sub-transaction SLRU buffer.                                                                             |
| `SubtransSLRU`               | Waiting to access the sub-transaction SLRU cache.                                                                             |
| `SyncRep`                    | Waiting to read or update information about the state of synchronous replication.                                             |
| `SyncScan`                   | Waiting to select the starting location of a synchronized table scan.                                                         |
| `TablespaceCreate`           | Waiting to create or drop a tablespace.                                                                                       |
| `TwoPhaseState`              | Waiting to read or update the state of prepared transactions.                                                                 |
| `WaitEventCustom`            | Waiting to read or update custom wait events information.                                                                     |
| `WaitLSN`                    | Waiting to read or update shared Wait-for-LSN state.                                                                          |
| `WALBufMapping`              | Waiting to replace a page in WAL buffers.                                                                                     |
| `WALInsert`                  | Waiting to insert WAL data into a memory buffer.                                                                              |
| `WALSummarizer`              | Waiting to read or update WAL summarization state.                                                                            |
| `WALWrite`                   | Waiting for WAL buffers to be written to disk.                                                                                |
| `WrapLimitsVacuum`           | Waiting to update limits on transaction id and multixact consumption.                                                         |
| `XactBuffer`                 | Waiting for I/O on a transaction status SLRU buffer.                                                                          |
| `XactSLRU`                   | Waiting to access the transaction status SLRU cache.                                                                          |
| `XactTruncation`             | Waiting to execute `pg_xact_status` or update the oldest transaction ID available to it.                                      |
| `XidGen`                     | Waiting to allocate a new transaction ID.                                                                                     |

  

**Table 27.13. Wait Events of Type `Timeout`**

| `Timeout` Wait Event            | Description                                                                                            |
|---------------------------------|--------------------------------------------------------------------------------------------------------|
| `BaseBackupThrottle`            | Waiting during base backup when throttling activity.                                                   |
| `CheckpointWriteDelay`          | Waiting between writes while performing a checkpoint.                                                  |
| `CommitDelay`                   | Waiting for commit delay before WAL flush.                                                             |
| `PgSleep`                       | Waiting due to a call to `pg_sleep` or a sibling function.                                             |
| `RecoveryApplyDelay`            | Waiting to apply WAL during recovery because of a delay setting.                                       |
| `RecoveryRetrieveRetryInterval` | Waiting during recovery when WAL data is not available from any source (`pg_wal`, archive or stream).  |
| `RegisterSyncRequest`           | Waiting while sending synchronization requests to the checkpointer, because the request queue is full. |
| `SpinDelay`                     | Waiting while acquiring a contended spinlock.                                                          |
| `VacuumDelay`                   | Waiting in a cost-based vacuum delay point.                                                            |
| `VacuumTruncate`                | Waiting to acquire an exclusive lock to truncate off any empty pages at the end of a table vacuumed.   |
| `WalSummarizerError`            | Waiting after a WAL summarizer error.                                                                  |

  

Here are examples of how wait events can be viewed:

``` programlisting
SELECT pid, wait_event_type, wait_event FROM pg_stat_activity WHERE wait_event IS NOT NULL;
 pid  | wait_event_type | wait_event
------+-----------------+------------
 2540 | Lock            | relation
 6644 | LWLock          | ProcArray
(2 rows)
```

``` programlisting
SELECT a.pid, a.wait_event, w.description
  FROM pg_stat_activity a JOIN
       pg_wait_events w ON (a.wait_event_type = w.type AND
                            a.wait_event = w.name)
  WHERE a.wait_event IS NOT NULL AND a.state = 'active';
-[ RECORD 1 ]------------------------------------------------------​------------
pid         | 686674
wait_event  | WALInitSync
description | Waiting for a newly initialized WAL file to reach durable storage
```

### Note

Extensions can add `Extension`, `InjectionPoint`, and `LWLock` events to the lists shown in [Table 27.8](https://www.postgresql.org/docs/current/monitoring-stats.html#WAIT-EVENT-EXTENSION-TABLE "Table 27.8. Wait Events of Type Extension") and [Table 27.12](https://www.postgresql.org/docs/current/monitoring-stats.html#WAIT-EVENT-LWLOCK-TABLE "Table 27.12. Wait Events of Type Lwlock").

### 27.2.4. `pg_stat_replication`

The `pg_stat_replication` view will contain one row per WAL sender process, showing statistics about replication to that sender's connected standby server. Only directly connected standbys are listed; no information is available about downstream standby servers.

**Table 27.14. `pg_stat_replication` View**

[TABLE]

  

The lag times reported in the `pg_stat_replication` view are measurements of the time taken for recent WAL to be written, flushed and replayed and for the sender to know about it. These times represent the commit delay that was (or would have been) introduced by each synchronous commit level, if the remote server was configured as a synchronous standby. For an asynchronous standby, the `replay_lag` column approximates the delay before recent transactions became visible to queries. If the standby server has entirely caught up with the sending server and there is no more WAL activity, the most recently measured lag times will continue to be displayed for a short time and then show NULL.

Lag times work automatically for physical replication. Logical decoding plugins may optionally emit tracking messages; if they do not, the tracking mechanism will simply display NULL lag.

### Note

The reported lag times are not predictions of how long it will take for the standby to catch up with the sending server assuming the current rate of replay. Such a system would show similar times while new WAL is being generated, but would differ when the sender becomes idle. In particular, when the standby has caught up completely, `pg_stat_replication` shows the time taken to write, flush and replay the most recent reported WAL location rather than zero as some users might expect. This is consistent with the goal of measuring synchronous commit and transaction visibility delays for recent write transactions. To reduce confusion for users expecting a different model of lag, the lag columns revert to NULL after a short time on a fully replayed idle system. Monitoring systems should choose whether to represent this as missing data, zero or continue to display the last known value.

### 27.2.5. `pg_stat_replication_slots`

The `pg_stat_replication_slots` view will contain one row per logical replication slot, showing statistics about its usage.

**Table 27.15. `pg_stat_replication_slots` View**

[TABLE]

  

### 27.2.6. `pg_stat_wal_receiver`

The `pg_stat_wal_receiver` view will contain only one row, showing statistics about the WAL receiver from that receiver's connected server.

**Table 27.16. `pg_stat_wal_receiver` View**

[TABLE]

  

### 27.2.7. `pg_stat_recovery`

The `pg_stat_recovery` view will contain at most one row, showing statistics about the recovery state of the startup process. This view returns no rows when the server is not in recovery or the user does not have privileges of the `pg_read_all_stats` role.

**Table 27.17. `pg_stat_recovery` View**

[TABLE]

  

### 27.2.8. `pg_stat_recovery_prefetch`

The `pg_stat_recovery_prefetch` view will contain only one row. The columns `wal_distance`, `block_distance` and `io_depth` show current values, and the other columns show cumulative counters that can be reset with the `pg_stat_reset_shared` function.

**Table 27.18. `pg_stat_recovery_prefetch` View**

[TABLE]

  

### 27.2.9. `pg_stat_subscription`

**Table 27.19. `pg_stat_subscription` View**

[TABLE]

  

### 27.2.10. `pg_stat_subscription_stats`

The `pg_stat_subscription_stats` view will contain one row per subscription.

**Table 27.20. `pg_stat_subscription_stats` View**

[TABLE]

  

### 27.2.11. `pg_stat_ssl`

The `pg_stat_ssl` view will contain one row per backend or WAL sender process, showing statistics about SSL usage on this connection. It can be joined to `pg_stat_activity` or `pg_stat_replication` on the `pid` column to get more details about the connection.

**Table 27.21. `pg_stat_ssl` View**

[TABLE]

  

### 27.2.12. `pg_stat_gssapi`

The `pg_stat_gssapi` view will contain one row per backend, showing information about GSSAPI usage on this connection. It can be joined to `pg_stat_activity` or `pg_stat_replication` on the `pid` column to get more details about the connection.

**Table 27.22. `pg_stat_gssapi` View**

[TABLE]

  

### 27.2.13. `pg_stat_archiver`

The `pg_stat_archiver` view will always have a single row, containing data about the archiver process of the cluster.

**Table 27.23. `pg_stat_archiver` View**

[TABLE]

  

Normally, WAL files are archived in order, oldest to newest, but that is not guaranteed, and does not hold under special circumstances like when promoting a standby or after crash recovery. Therefore it is not safe to assume that all files older than `last_archived_wal` have also been successfully archived.

### 27.2.14. `pg_stat_io`

The `pg_stat_io` view will contain one row for each combination of backend type, target I/O object, and I/O context, showing cluster-wide I/O statistics. Combinations which do not make sense are omitted.

Currently, I/O on relations (e.g. tables, indexes) and WAL activity are tracked. However, relation I/O which bypasses shared buffers (e.g. when moving a table from one tablespace to another) is currently not tracked.

**Table 27.24. `pg_stat_io` View**

[TABLE]

  

Some backend types never perform I/O operations on some I/O objects and/or in some I/O contexts. These rows are omitted from the view. For example, the checkpointer does not checkpoint temporary tables, so there will be no rows for `backend_type` `checkpointer` and `object` `temp relation`.

In addition, some I/O operations will never be performed either by certain backend types or on certain I/O objects and/or in certain I/O contexts. These cells will be NULL. For example, temporary tables are not `fsync`ed, so `fsyncs` will be NULL for `object` `temp relation`. Also, the background writer does not perform reads, so `reads` will be NULL in rows for `backend_type` `background writer`.

For the `object` `wal`, `fsyncs` and `fsync_time` track the fsync activity of WAL files done in `issue_xlog_fsync`. `writes` and `write_time` track the write activity of WAL files done in `XLogWrite`. See [Section 28.5](https://www.postgresql.org/docs/current/wal-configuration.html "28.5. WAL Configuration") for more information.

`pg_stat_io` can be used to inform database tuning. For example:

- A high `evictions` count can indicate that shared buffers should be increased.

- Client backends rely on the checkpointer to ensure data is persisted to permanent storage. Large numbers of `fsyncs` by `client backend`s could indicate a misconfiguration of shared buffers or of the checkpointer. More information on configuring the checkpointer can be found in [Section 28.5](https://www.postgresql.org/docs/current/wal-configuration.html "28.5. WAL Configuration").

- Normally, client backends should be able to rely on auxiliary processes like the checkpointer and the background writer to write out dirty data as much as possible. Large numbers of writes by client backends could indicate a misconfiguration of shared buffers or of the checkpointer. More information on configuring the checkpointer can be found in [Section 28.5](https://www.postgresql.org/docs/current/wal-configuration.html "28.5. WAL Configuration").

### Note

Columns tracking I/O wait time will only be non-zero when [track_io_timing](https://www.postgresql.org/docs/current/runtime-config-statistics.html#GUC-TRACK-IO-TIMING) is enabled. The user should be careful when referencing these columns in combination with their corresponding I/O operations in case `track_io_timing` was not enabled for the entire time since the last stats reset.

### 27.2.15. `pg_stat_lock`

The `pg_stat_lock` view will contain one row for each lock type, showing cluster-wide locks statistics.

**Table 27.25. `pg_stat_lock` View**

[TABLE]

  

### 27.2.16. `pg_stat_bgwriter`

The `pg_stat_bgwriter` view will always have a single row, containing data about the background writer of the cluster.

**Table 27.26. `pg_stat_bgwriter` View**

[TABLE]

  

### 27.2.17. `pg_stat_checkpointer`

The `pg_stat_checkpointer` view will always have a single row, containing data about the checkpointer process of the cluster.

**Table 27.27. `pg_stat_checkpointer` View**

[TABLE]

  

Checkpoints may be skipped if the server has been idle since the last one. `num_timed` and `num_requested` count both completed and skipped checkpoints, while `num_done` tracks only the completed ones. Similarly, restartpoints may be skipped if the last replayed checkpoint record is already the last restartpoint. `restartpoints_timed` and `restartpoints_req` count both completed and skipped restartpoints, while `restartpoints_done` tracks only the completed ones.

### 27.2.18. `pg_stat_wal`

The `pg_stat_wal` view will always have a single row, containing data about WAL activity of the cluster.

**Table 27.28. `pg_stat_wal` View**

[TABLE]

  

### 27.2.19. `pg_stat_database`

The `pg_stat_database` view will contain one row for each database in the cluster, plus one for shared objects, showing database-wide statistics.

**Table 27.29. `pg_stat_database` View**

[TABLE]

  

### 27.2.20. `pg_stat_database_conflicts`

The `pg_stat_database_conflicts` view will contain one row per database, showing database-wide statistics about query cancels occurring due to conflicts with recovery on standby servers. This view will only contain information on standby servers, since conflicts do not occur on primary servers.

**Table 27.30. `pg_stat_database_conflicts` View**

[TABLE]

  

### 27.2.21. `pg_stat_all_tables`

The `pg_stat_all_tables` view will contain one row for each table in the current database (including TOAST tables), showing statistics about accesses to that specific table. The `pg_stat_user_tables` and `pg_stat_sys_tables` views contain the same information, but filtered to only show user and system tables respectively.

**Table 27.31. `pg_stat_all_tables` View**

[TABLE]

  

### 27.2.22. `pg_stat_autovacuum_scores`

The `pg_stat_autovacuum_scores` view will contain one row for each table in the current database (including TOAST tables), showing the current autovacuum scores for that specific table. Autovacuum prioritizes tables deemed eligible for processing based on their `score`, with higher scores indicating higher priority. See [Section 24.1.6.1](https://www.postgresql.org/docs/current/routine-vacuuming.html#AUTOVACUUM-PRIORITY "24.1.6.1. Autovacuum Prioritization") for more information.

While this view generates its results the same way that autovacuum workers do, it does so using the current source information, which might differ from the source information that an autovacuum worker sees when it gathers its list of tables to process. Therefore, this view is not a completely reliable indicator of which tables autovacuum will process and what order it will process them.

**Table 27.32. `pg_stat_autovacuum_scores` View**

[TABLE]

  

### 27.2.23. `pg_stat_all_indexes`

The `pg_stat_all_indexes` view will contain one row for each index in the current database, showing statistics about accesses to that specific index. The `pg_stat_user_indexes` and `pg_stat_sys_indexes` views contain the same information, but filtered to only show user and system indexes respectively.

**Table 27.33. `pg_stat_all_indexes` View**

[TABLE]

  

Indexes can be used by simple index scans, “bitmap” index scans, and the optimizer. In a bitmap scan the output of several indexes can be combined via AND or OR rules, so it is difficult to associate individual heap row fetches with specific indexes when a bitmap scan is used. Therefore, a bitmap scan increments the `pg_stat_all_indexes`.`idx_tup_read` count(s) for the index(es) it uses, and it increments the `pg_stat_all_tables`.`idx_tup_fetch` count for the table, but it does not affect `pg_stat_all_indexes`.`idx_tup_fetch`. The optimizer also accesses indexes to check for supplied constants whose values are outside the recorded range of the optimizer statistics because the optimizer statistics might be stale.

### Note

The `idx_tup_read` and `idx_tup_fetch` counts can be different even without any use of bitmap scans, because `idx_tup_read` counts index entries retrieved from the index while `idx_tup_fetch` counts live rows fetched from the table. The latter will be less if any dead or not-yet-committed rows are fetched using the index, or if any heap fetches are avoided by means of an index-only scan.

### Note

Index scans may sometimes perform multiple index searches per execution. Each index search increments `pg_stat_all_indexes`.`idx_scan`, so it's possible for the count of index scans to significantly exceed the total number of index scan executor node executions.

This can happen with queries that use certain SQL constructs to search for rows matching any value out of a list or array of multiple scalar values (see [Section 9.26](https://www.postgresql.org/docs/current/functions-comparisons.html "9.26. Row and Array Comparisons")). It can also happen to queries with a *`column_name`*` = `*`value1`*` OR `*`column_name`*` = `*`value2`*` ...` construct, though only when the optimizer transforms the construct into an equivalent multi-valued array representation. Similarly, when B-tree index scans use the skip scan optimization, an index search is performed each time the scan is repositioned to the next index leaf page that might have matching tuples (see [Section 11.3](https://www.postgresql.org/docs/current/indexes-multicolumn.html "11.3. Multicolumn Indexes")).

### Tip

`EXPLAIN ANALYZE` outputs the total number of index searches performed by each index scan node. See [Section 14.1.2](https://www.postgresql.org/docs/current/using-explain.html#USING-EXPLAIN-ANALYZE "14.1.2. EXPLAIN ANALYZE") for an example demonstrating how this works.

### 27.2.24. `pg_statio_all_tables`

The `pg_statio_all_tables` view will contain one row for each table in the current database (including TOAST tables), showing statistics about I/O on that specific table. The `pg_statio_user_tables` and `pg_statio_sys_tables` views contain the same information, but filtered to only show user and system tables respectively.

**Table 27.34. `pg_statio_all_tables` View**

[TABLE]

  

### 27.2.25. `pg_statio_all_indexes`

The `pg_statio_all_indexes` view will contain one row for each index in the current database, showing statistics about I/O on that specific index. The `pg_statio_user_indexes` and `pg_statio_sys_indexes` views contain the same information, but filtered to only show user and system indexes respectively.

**Table 27.35. `pg_statio_all_indexes` View**

[TABLE]

  

### 27.2.26. `pg_statio_all_sequences`

The `pg_statio_all_sequences` view will contain one row for each sequence in the current database, showing statistics about I/O on that specific sequence.

**Table 27.36. `pg_statio_all_sequences` View**

[TABLE]

  

### 27.2.27. `pg_stat_user_functions`

The `pg_stat_user_functions` view will contain one row for each tracked function, showing statistics about executions of that function. The [track_functions](https://www.postgresql.org/docs/current/runtime-config-statistics.html#GUC-TRACK-FUNCTIONS) parameter controls exactly which functions are tracked.

**Table 27.37. `pg_stat_user_functions` View**

[TABLE]

  

### 27.2.28. `pg_stat_slru`

PostgreSQL accesses certain on-disk information via `SLRU` (*simple least-recently-used*) caches. The `pg_stat_slru` view will contain one row for each tracked SLRU cache, showing statistics about access to cached pages.

For each `SLRU` cache that's part of the core server, there is a configuration parameter that controls its size, with the suffix `_buffers` appended.

**Table 27.38. `pg_stat_slru` View**

[TABLE]

  

### 27.2.29. Statistics Functions

Other ways of looking at the statistics can be set up by writing queries that use the same underlying statistics access functions used by the standard views shown above. For details such as the functions' names, consult the definitions of the standard views. (For example, in psql you could issue `\d+ pg_stat_activity`.) The access functions for per-database statistics take a database OID as an argument to identify which database to report on. The per-table and per-index functions take a table or index OID. The functions for per-function statistics take a function OID. Note that only tables, indexes, and functions in the current database can be seen with these functions.

Additional functions related to the cumulative statistics system are listed in [Table 27.39](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-STATS-FUNCS-TABLE "Table 27.39. Additional Statistics Functions").

**Table 27.39. Additional Statistics Functions**

[TABLE]

  

### Warning

Using `pg_stat_reset()` also resets counters that autovacuum uses to determine when to trigger a vacuum or an analyze. Resetting these counters can cause autovacuum to not perform necessary work, which can cause problems such as table bloat or out-dated table statistics. A database-wide `ANALYZE` is recommended after the statistics have been reset.

`pg_stat_get_activity`, the underlying function of the `pg_stat_activity` view, returns a set of records containing all the available information about each backend process. Sometimes it may be more convenient to obtain just a subset of this information. In such cases, another set of per-backend statistics access functions can be used; these are shown in [Table 27.40](https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-STATS-BACKEND-FUNCS-TABLE "Table 27.40. Per-Backend Statistics Functions"). These access functions use the session's backend ID number, which is a small integer (\>= 0) that is distinct from the backend ID of any concurrent session, although a session's ID can be recycled as soon as it exits. The backend ID is used, among other things, to identify the session's temporary schema if it has one. The function `pg_stat_get_backend_idset` provides a convenient way to list all the active backends' ID numbers for invoking these functions. For example, to show the PIDs and current queries of all backends:

``` programlisting
SELECT pg_stat_get_backend_pid(backendid) AS pid,
       pg_stat_get_backend_activity(backendid) AS query
FROM pg_stat_get_backend_idset() AS backendid;
```

**Table 27.40. Per-Backend Statistics Functions**

[TABLE]
