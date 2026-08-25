-- 只读视图与 agent_ro 账号（方案 §3.2 列名契约 ← §3A.6 虚拟环境映射）
-- 视图输出列名即工具契约出参，未来切真实系统时按同列名重建即可
-- 执行方式：psql -v agent_ro_password="$AGENT_RO_PASSWORD" -f views.sql（需 postgres 超级用户或 thingsboard 库 owner）
-- 视图默认以属主权限执行（security definer 语义），因此 agent_ro 只需对视图的 SELECT，无需任何基表权限

-- ========== 6 张只读视图 ==========

-- V1 报警/警情：支撑 alarm.query
-- TB 原生 alarm.status（ACTIVE_UNACK 等）映射为契约枚举；误报结论存在 alarm.details.verdict
CREATE OR REPLACE VIEW v_agent_alarm AS
SELECT
    a.id::text                              AS alarm_id,
    to_timestamp(a.start_ts / 1000.0)       AS ts,
    d.additional_info::jsonb ->> 'unit_id'  AS unit_id,
    d.additional_info::jsonb ->> 'unit_name' AS unit_name,
    d.additional_info::jsonb ->> 'building' AS building,
    d.name                                  AS device_id,
    d.label                                 AS device_name,
    a.type                                  AS alarm_type,
    CASE
        WHEN a.additional_info::jsonb ->> 'verdict' = '误报' THEN '误报'
        WHEN a.cleared          THEN '已处理'
        WHEN a.acknowledged     THEN '处理中'
        ELSE '未处理'
    END                                     AS status,
    d.additional_info::jsonb ->> 'location' AS location_desc
FROM alarm a
JOIN device d ON d.id = a.originator_id;

-- V2 设备状态：支撑 device.query_status；心跳超 5 分钟未刷新判定离线
CREATE OR REPLACE VIEW v_agent_device AS
SELECT
    d.name                                  AS device_id,
    d.label                                 AS device_name,
    d.additional_info::jsonb ->> 'profile'  AS device_type,
    d.additional_info::jsonb ->> 'unit_id'  AS unit_id,
    d.additional_info::jsonb ->> 'building' AS building,
    d.additional_info::jsonb ->> 'location' AS location_desc,
    (hb.ts IS NOT NULL AND hb.ts > (extract(epoch FROM now()) * 1000 - 300000))::boolean AS online,
    to_timestamp(hb.ts / 1000.0)            AS last_heartbeat_ts
FROM device d
LEFT JOIN LATERAL (
    SELECT k.ts
    FROM ts_kv k
    JOIN key_dictionary kd ON kd.key_id = k.key
    WHERE k.entity_id = d.id AND kd.key = 'heartbeat'
    ORDER BY k.ts DESC
    LIMIT 1
) hb ON true;

-- V3 水系统：支撑 water.query（实时值 = ts 最新一行；近 24h 趋势由工具按 ts 过滤）
CREATE OR REPLACE VIEW v_agent_water AS
SELECT
    d.name                                  AS sensor_id,
    d.additional_info::jsonb ->> 'unit_id'  AS unit_id,
    d.additional_info::jsonb ->> 'building' AS building,
    d.additional_info::jsonb ->> 'location' AS location,
    kd.key                                  AS metric,
    COALESCE(k.dbl_v, k.long_v::double precision) AS value,
    CASE kd.key
        WHEN 'water_level' THEN '%'
        WHEN 'pressure'    THEN 'MPa'
        ELSE 'state'
    END                                     AS unit,
    to_timestamp(k.ts / 1000.0)             AS ts
FROM ts_kv k
JOIN key_dictionary kd ON kd.key_id = k.key
JOIN device d ON d.id = k.entity_id
WHERE kd.key IN ('water_level', 'pressure', 'pump_status');

-- V4 电气火灾：支撑 elec.query；alarm_flag = 该探测器近 24h 存在"故障"告警
CREATE OR REPLACE VIEW v_agent_elec AS
SELECT
    d.name                                  AS sensor_id,
    d.additional_info::jsonb ->> 'unit_id'  AS unit_id,
    d.additional_info::jsonb ->> 'building' AS building,
    d.additional_info::jsonb ->> 'location' AS location,
    MAX(CASE WHEN kd.key = 'residual_current' THEN COALESCE(k.dbl_v, k.long_v::double precision) END) AS residual_current,
    MAX(CASE WHEN kd.key = 'temperature'      THEN COALESCE(k.dbl_v, k.long_v::double precision) END) AS temperature,
    EXISTS (
        SELECT 1 FROM alarm a
        WHERE a.originator_id = d.id
          AND a.type = '故障'
          AND a.start_ts > (extract(epoch FROM now()) * 1000 - 86400000)
    )                                       AS alarm_flag,
    to_timestamp(MAX(k.ts) / 1000.0)        AS ts
FROM ts_kv k
JOIN key_dictionary kd ON kd.key_id = k.key
JOIN device d ON d.id = k.entity_id
WHERE kd.key IN ('residual_current', 'temperature')
GROUP BY d.id, d.name, d.additional_info;

-- V5 巡检：支撑 inspect.query（业务数据，直读 sim_business）
CREATE OR REPLACE VIEW v_agent_inspect AS
SELECT
    record_id,
    plan_id,
    unit_id,
    building,
    inspector,
    planned_ts,
    finished_ts,
    result
FROM sim_business.inspect_record;

-- V6 单位档案：支撑 unit.query（电话为明文存储，脱敏在工具层按角色执行，见方案 §6.4）
CREATE OR REPLACE VIEW v_agent_unit AS
SELECT
    unit_id,
    unit_name,
    address,
    owner_name    AS fire_owner_name,
    owner_phone   AS fire_owner_phone,
    manager_name  AS fire_manager_name,
    manager_phone AS fire_manager_phone
FROM sim_business.unit;

-- ========== agent_ro 只读账号（方案 §3.1 五条硬性要求） ==========

DROP ROLE IF EXISTS agent_ro;
CREATE ROLE agent_ro LOGIN PASSWORD :'agent_ro_password';

-- 只授 schema 使用权 + 6 张视图的 SELECT；不授任何基表权限，写操作天然被拒
GRANT USAGE ON SCHEMA public TO agent_ro;
GRANT USAGE ON SCHEMA sim_business TO agent_ro;
GRANT SELECT ON v_agent_alarm, v_agent_device, v_agent_water, v_agent_elec, v_agent_inspect, v_agent_unit TO agent_ro;

-- 常用过滤字段索引（W3 时延优化可再调）
CREATE INDEX IF NOT EXISTS idx_ts_kv_entity_ts ON ts_kv (entity_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_alarm_originator_ts ON alarm (originator_id, start_ts DESC);
CREATE INDEX IF NOT EXISTS idx_inspect_planned ON sim_business.inspect_record (planned_ts);
