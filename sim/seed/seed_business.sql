-- 业务数据 seed：单位档案 / 值班表 / 巡检计划与记录（巡检是业务数据而非遥测，独立于 ThingsBoard 实体表）
-- 幂等：主键固定 + ON CONFLICT DO NOTHING；日期用 CURRENT_DATE 相对生成，保证任何时刻重置后数据形态一致

CREATE SCHEMA IF NOT EXISTS sim_business;

CREATE TABLE IF NOT EXISTS sim_business.unit (
    unit_id      text PRIMARY KEY,
    unit_name    text NOT NULL,
    address      text NOT NULL,
    owner_name   text NOT NULL,
    owner_phone  text NOT NULL,
    manager_name text NOT NULL,
    manager_phone text NOT NULL
);

CREATE TABLE IF NOT EXISTS sim_business.duty_shift (
    duty_date  date NOT NULL,
    staff_name text NOT NULL,
    role       text NOT NULL,
    PRIMARY KEY (duty_date, staff_name)
);

CREATE TABLE IF NOT EXISTS sim_business.inspect_record (
    record_id   text PRIMARY KEY,
    plan_id     text NOT NULL,
    unit_id     text NOT NULL REFERENCES sim_business.unit(unit_id),
    building    text NOT NULL,
    inspector   text NOT NULL,
    planned_ts  timestamptz NOT NULL,
    finished_ts timestamptz,
    result      text NOT NULL CHECK (result IN ('正常', '异常', '未检'))
);

INSERT INTO sim_business.unit (unit_id, unit_name, address, owner_name, owner_phone, manager_name, manager_phone)
VALUES ('UNIT-DEMO-001', '示范科创园有限公司', '示范市科创路 3 号', '王建国', '13800000001', '李秀英', '13800000002')
ON CONFLICT DO NOTHING;

INSERT INTO sim_business.duty_shift (duty_date, staff_name, role)
VALUES
    (CURRENT_DATE, '张伟', '值班员'),
    (CURRENT_DATE, '刘洋', '值班员'),
    (CURRENT_DATE, '陈静', '安全主管')
ON CONFLICT DO NOTHING;

-- S7 剧本：本周巡检计划 20 项 = 完成 14（含异常 2）+ 未检 4 + 进行中 2
-- 另回填 90 天历史记录（每周 20 条），供"上周巡检完成度"类查询
WITH plan AS (
    SELECT
        gs AS idx,
        date_trunc('week', CURRENT_DATE) + ((gs % 5) || ' days')::interval AS planned_day
    FROM generate_series(1, 20) AS gs
)
INSERT INTO sim_business.inspect_record
    (record_id, plan_id, unit_id, building, inspector, planned_ts, finished_ts, result)
SELECT
    'INS-W0-' || lpad(idx::text, 3, '0'),
    'PLAN-W0-' || lpad(idx::text, 3, '0'),
    'UNIT-DEMO-001',
    CASE WHEN idx % 2 = 0 THEN '3号楼' ELSE '3号食堂' END,
    '张伟',
    planned_day + interval '9 hours',
    CASE
        WHEN idx <= 14 THEN planned_day + interval '10 hours'
        ELSE NULL
    END,
    CASE
        WHEN idx <= 12 THEN '正常'
        WHEN idx <= 14 THEN '异常'
        ELSE '未检'
    END
FROM plan
ON CONFLICT DO NOTHING;

WITH history AS (
    SELECT
        w AS week_offset,
        gs AS idx,
        date_trunc('week', CURRENT_DATE) - (w || ' weeks')::interval
            + ((gs % 5) || ' days')::interval AS planned_day
    FROM generate_series(1, 12) AS w
    CROSS JOIN generate_series(1, 20) AS gs
)
INSERT INTO sim_business.inspect_record
    (record_id, plan_id, unit_id, building, inspector, planned_ts, finished_ts, result)
SELECT
    'INS-H' || week_offset || '-' || lpad(idx::text, 3, '0'),
    'PLAN-H' || week_offset || '-' || lpad(idx::text, 3, '0'),
    'UNIT-DEMO-001',
    CASE WHEN idx % 2 = 0 THEN '3号楼' ELSE '3号食堂' END,
    CASE WHEN idx % 3 = 0 THEN '刘洋' ELSE '张伟' END,
    planned_day + interval '9 hours',
    planned_day + interval '10 hours',
    CASE WHEN idx % 10 = 0 THEN '异常' ELSE '正常' END
FROM history
ON CONFLICT DO NOTHING;
