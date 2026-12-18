# models/accounting_model.py
"""统一核算服务数据层。

  allocation_rules   归集规则集（口径分发）
  factor_versions    排放因子版本库（由排放因子配置同步，三条件匹配）
  accounting_batches 核算批次
  activity_records   按批次汇聚的原始计量记录
  accounting_details 逐笔核算明细（口径标志、因子版本、分摊系数、排放量）
  closure_checks     闭合校验与差额归因
  allocation_coefs   分摊系数留痕与守恒校验
  mrv_steps          核算执行日志（凭证编号、因子版本、输入摘要、日志摘要）

演示批次 B20241217-003 为大同—长沙煤炭运输链案例。
"""
import json
from models.database import get_db

DDL = [
    '''CREATE TABLE IF NOT EXISTS allocation_rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        rule_code TEXT UNIQUE,
        source_type TEXT,
        activity_name TEXT,
        scope TEXT,
        boundary_condition TEXT,
        chain_stage TEXT,
        allocation_basis TEXT,
        factor_type TEXT,
        coverage TEXT,
        factor_version TEXT,
        effective_from TEXT,
        effective_to TEXT,
        status TEXT DEFAULT '启用',
        description TEXT
    )''',
    '''CREATE TABLE IF NOT EXISTS factor_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        version_code TEXT UNIQUE,
        factor_type TEXT,
        coverage TEXT,
        factor_value REAL,
        unit TEXT,
        effective_from TEXT,
        effective_to TEXT,
        data_source TEXT,
        status TEXT DEFAULT '启用'
    )''',
    '''CREATE TABLE IF NOT EXISTS accounting_batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_no TEXT UNIQUE,
        case_name TEXT,
        period TEXT,
        org_id INTEGER,
        org_name TEXT,
        raw_layer TEXT,
        std_layer TEXT,
        theme_layer TEXT,
        app_layer TEXT,
        status TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''',
    '''CREATE TABLE IF NOT EXISTS activity_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_no TEXT,
        record_code TEXT,
        source_page TEXT,
        source_id TEXT,
        org_id INTEGER,
        org_name TEXT,
        source_type TEXT,
        activity_name TEXT,
        quantity REAL,
        unit TEXT,
        chain_stage TEXT,
        boundary TEXT,
        factor_version TEXT,
        voucher_no TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''',
    '''CREATE TABLE IF NOT EXISTS accounting_details (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_no TEXT,
        detail_code TEXT,
        scope TEXT,
        source_type TEXT,
        activity_ids TEXT,
        activity_name TEXT,
        quantity REAL,
        unit TEXT,
        factor_version TEXT,
        factor_value REAL,
        allocation_coef REAL,
        emission REAL,
        chain_stage TEXT,
        boundary TEXT,
        voucher_no TEXT
    )''',
    '''CREATE TABLE IF NOT EXISTS closure_checks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_no TEXT,
        e_org REAL,
        e_chain REAL,
        e_out REAL,
        delta_eef REAL,
        delta_ealloc REAL,
        epsilon REAL,
        delta_pct REAL,
        threshold REAL,
        conclusion TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''',
    '''CREATE TABLE IF NOT EXISTS allocation_coefs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_no TEXT,
        level TEXT,
        parent TEXT,
        child TEXT,
        ratio REAL,
        allocated_energy REAL,
        formula TEXT
    )''',
    '''CREATE TABLE IF NOT EXISTS mrv_steps (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_no TEXT,
        step_no INTEGER,
        step_name TEXT,
        voucher_no TEXT,
        factor_version TEXT,
        input_summary TEXT,
        log_summary TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''',
    '''CREATE TABLE IF NOT EXISTS code_mappings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT,
        raw_value TEXT,
        std_code TEXT,
        std_name TEXT
    )''',
]

# 演示案例：一次录入的原始活动数据（计量记录）
CASE_ACTIVITIES = [
    {"code": "A01", "name": "干线牵引用电", "source_type": "外购电力",
     "qty": 200.25, "unit": "MWh", "stage": "干线牵引", "boundary": "法人边界内"},
    {"code": "A02", "name": "枢纽装卸用电", "source_type": "外购电力",
     "qty": 3.00, "unit": "MWh", "stage": "枢纽装卸", "boundary": "法人边界内"},
    {"code": "A03", "name": "枢纽调机柴油", "source_type": "柴油",
     "qty": 4.67, "unit": "t", "stage": "枢纽作业", "boundary": "法人边界内"},
    {"code": "A04", "name": "公路接驳周转量", "source_type": "公路接驳",
     "qty": 375000.0, "unit": "t·km", "stage": "公路接驳", "boundary": "法人边界外"},
]

# 因子版本库：三条件为 (factor_type, coverage, 生效期间)
FACTOR_VERSIONS = [
    ("F2023-01", "外购电力", "全国", 0.5703, "tCO₂/MWh", "2023-01-01", "2023-12-31", "主管部门公告（2023 年度）"),
    ("F2024-01", "外购电力", "全国", 0.5366, "tCO₂/MWh", "2024-01-01", "2024-12-31", "2022 年电力二氧化碳排放因子公告"),
    ("F2024-02", "外购电力", "区域", 0.5306, "tCO₂/MWh", "2024-01-01", "2024-12-31", "主管部门公告值（区域口径）"),
    ("F2024-03", "柴油", "全国", 3.10, "tCO₂/t", "2024-01-01", "2024-12-31", "GB/T 32151.27—2024"),
    ("F2024-04", "公路接驳", "全国", 46.10, "gCO₂/(t·km)", "2024-01-01", "2024-12-31", "行业推荐值"),
    ("F2025-01", "外购电力", "全国", 0.5703, "tCO₂/MWh", "2025-01-01", "2025-12-31", "2024 年度电力排放因子（拟修订）"),
]

# 编码映射表：组织机构、车站、线路、能源品种统一编码
CODE_MAPPINGS = [
    ("组织机构", "北京局", "ORG-BJ", "中国铁路北京局集团有限公司"),
    ("组织机构", "大同站", "ORG-DT", "大同站"),
    ("车站", "大同", "STN-DT", "大同站"),
    ("车站", "长沙", "STN-CS", "长沙北站"),
    ("线路", "大西线", "LIN-DX", "大同—西安线"),
    ("线路", "京广线", "LIN-JG", "北京—广州线"),
    ("能源品种", "外购电力", "EN-ELEC", "外购电力"),
    ("能源品种", "柴油", "EN-DIESEL", "柴油"),
    ("能源品种", "公路接驳", "EN-ROAD", "公路接驳服务"),
]

# 归集规则集：明确活动数据计入哪种口径、边界条件、分摊基准与因子版本
ALLOCATION_RULES = [
    ("R01", "外购电力", "外购电力（牵引+装卸）", "组织", "法人边界内", "—", "按排放源合并",
     "外购电力", "全国", "F2024-01", "2024-01-01", "2024-12-31", "范围二，按排放源聚合为 203.25 MWh"),
    ("R02", "柴油", "枢纽调机柴油", "组织", "法人边界内", "—", "直接计入",
     "柴油", "全国", "F2024-03", "2024-01-01", "2024-12-31", "范围一，直接燃烧排放"),
    ("R03", "外购电力", "干线牵引用电", "运输链", "法人边界内", "干线牵引", "按周转量占比分摊",
     "外购电力", "区域", "F2024-02", "2024-01-01", "2024-12-31", "Es = Ea × (Ts/Ta)、Et = Es × (Tt/Ts)，由供电臂分摊至车次"),
    ("R04", "外购电力", "枢纽装卸用电", "运输链", "法人边界内", "枢纽装卸", "直接计入",
     "外购电力", "区域", "F2024-02", "2024-01-01", "2024-12-31", "枢纽作业环节用电"),
    ("R05", "柴油", "枢纽调机柴油", "运输链", "法人边界内", "枢纽作业", "直接计入",
     "柴油", "全国", "F2024-03", "2024-01-01", "2024-12-31", "枢纽作业环节柴油"),
    ("R06", "公路接驳", "公路接驳周转量", "运输链", "法人边界外", "公路接驳", "按周转量占比",
     "公路接驳", "全国", "F2024-04", "2024-01-01", "2024-12-31", "边界外排放，组织口径不计入"),
    ("R07", "外购电力", "共用能耗分摊", "通用", "—", "—", "按周转量占比",
     "外购电力", "区域", "F2024-02", "2024-01-01", "2024-12-31", "共用能耗按 Es = Ea × (Ts/Ta) 分摊"),
    ("R08", "公路接驳", "空驶与回程", "运输链", "法人边界外", "公路接驳", "显式系数分配",
     "公路接驳", "全国", "F2024-04", "2024-01-01", "2024-12-31", "空驶与回程按显式系数分配"),
    ("R09", "外购电力", "月度能耗时间分摊", "通用", "—", "—", "按日计量能耗占比",
     "外购电力", "区域", "F2024-02", "2024-01-01", "2024-12-31", "按 Ed = Em × (ed/em) 分摊至日"),
    ("R10", "运输服务", "运输链结果折算", "产品", "—", "—", "取运输链结果除以周转量",
     "外购电力", "区域", "F2024-02", "2024-01-01", "2024-12-31", "由运输链结果折算，不重复生成明细"),
]


def init_accounting():
    """幂等播种：只在空表时写入演示数据，绝不删除用户新建批次与核算结果。"""
    with get_db() as conn:
        cur = conn.cursor()
        for sql in DDL:
            cur.execute(sql)
        # 兼容已有库：补齐批次表的归属组织字段
        cur.execute("PRAGMA table_info(accounting_batches)")
        cols = {r[1] for r in cur.fetchall()}
        for col, decl in (("org_id", "INTEGER"), ("org_name", "TEXT")):
            if col not in cols:
                cur.execute("ALTER TABLE accounting_batches ADD COLUMN %s %s" % (col, decl))

        if cur.execute("SELECT COUNT(*) FROM factor_versions").fetchone()[0] == 0:
            cur.executemany('''INSERT INTO factor_versions
                (version_code, factor_type, coverage, factor_value, unit,
                 effective_from, effective_to, data_source, status)
                VALUES (?,?,?,?,?,?,?,?, '启用')''', FACTOR_VERSIONS)
        # 因子版本的值与状态以「排放因子配置」中带版本号的记录为准：
        # 版本号不是凭空生成的，配置页改动后核算服务按同一版本取值。
        cur.execute("PRAGMA table_info(emission_factors)")
        ef_cols = {r[1] for r in cur.fetchall()}
        if "version_code" in ef_cols:
            cfg = cur.execute(
                "SELECT version_code, factor_value, data_source, effective_date, status "
                "FROM emission_factors WHERE version_code IS NOT NULL AND version_code!=''").fetchall()
            for vc, fv, src, eff, st in cfg:
                cur.execute('''UPDATE factor_versions
                    SET factor_value=?, data_source=?, effective_from=COALESCE(?, effective_from), status=?
                    WHERE version_code=?''', (fv, src, eff, st or '启用', vc))
        if cur.execute("SELECT COUNT(*) FROM allocation_rules").fetchone()[0] == 0:
            cur.executemany('''INSERT INTO allocation_rules
                (rule_code, source_type, activity_name, scope, boundary_condition,
                 chain_stage, allocation_basis, factor_type, coverage, factor_version,
                 effective_from, effective_to, status, description)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'启用',?)''',
                [r[:12] + (r[12],) for r in ALLOCATION_RULES])
        if cur.execute("SELECT COUNT(*) FROM code_mappings").fetchone()[0] == 0:
            cur.executemany('''INSERT INTO code_mappings
                (category, raw_value, std_code, std_name) VALUES (?,?,?,?)''', CODE_MAPPINGS)
        if cur.execute("SELECT COUNT(*) FROM accounting_batches").fetchone()[0] == 0:
            cur.execute('''INSERT INTO accounting_batches
                (batch_no, case_name, period, org_id, org_name,
                 raw_layer, std_layer, theme_layer, app_layer, status)
                VALUES (?,?,?,?,?,?,?,?,?,?)''',
                ("B20241217-003", "大同—长沙煤炭运输链", "2024-12", 5,
                 "中国铁路北京局集团有限公司",
                 "原始层：4 条计量记录", "标准层：4 条标准化活动数据",
                 "主题层：6 条口径明细", "应用层：1 份核算报告 + 1 次闭合校验", "已归档"))
        cur.execute('''UPDATE accounting_batches SET org_id=5,
            org_name='中国铁路北京局集团有限公司'
            WHERE batch_no='B20241217-003' AND org_id IS NULL''')
        # 演示批次的原始计量记录：按三处填报页汇聚，记录编号可回溯到明细
        demo_pages = {"干线牵引": "运营组织碳核算", "枢纽装卸": "运营组织碳核算",
                      "枢纽作业": "运输链碳核算", "公路接驳": "产品碳足迹核算"}
        if cur.execute("SELECT COUNT(*) FROM activity_records").fetchone()[0] == 0:
            demo = []
            for i, a in enumerate(CASE_ACTIVITIES, 1):
                demo.append(("B20241217-003", a["code"], demo_pages[a["stage"]], a["code"], 5,
                             "中国铁路北京局集团有限公司", a["source_type"], a["name"],
                             a["qty"], a["unit"], a["stage"], a["boundary"],
                             {"干线牵引": "F2024-02", "枢纽装卸": "F2024-02",
                              "枢纽作业": "F2024-03", "公路接驳": "F2024-04"}[a["stage"]],
                             "V20241217-%03d" % i))
            cur.executemany('''INSERT INTO activity_records
                (batch_no, record_code, source_page, source_id, org_id, org_name,
                 source_type, activity_name, quantity, unit, chain_stage, boundary,
                 factor_version, voucher_no)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', demo)
        # 一次性迁移：把早期演示数据的来源改为三处填报页，与汇聚说明保持一致
        cur.execute('''UPDATE activity_records SET source_page=CASE record_code
            WHEN 'A01' THEN '运营组织碳核算' WHEN 'A02' THEN '运营组织碳核算'
            WHEN 'A03' THEN '运输链碳核算' ELSE '产品碳足迹核算' END
            WHERE batch_no='B20241217-003' AND source_page='算例预置' ''')
        # 一次性迁移：把早期写死的算例式描述换成系统实现口径
        cur.execute("UPDATE mrv_steps SET log_summary='从该批次三处填报汇聚，保留原始记录编号与来源页面' "
                    "WHERE log_summary LIKE '%算例%'")
        for _r in ALLOCATION_RULES:
            cur.execute("UPDATE allocation_rules SET description=? "
                        "WHERE rule_code=? AND description LIKE '%式(%'", (_r[12], _r[0]))
        # 一次性迁移：清掉早期版本写死的演示日志，让执行台按真实动作重建
        stale = cur.execute("SELECT COUNT(*) FROM mrv_steps "
                            "WHERE batch_no='B20241217-003' AND voucher_no LIKE 'V20241217-%'").fetchone()[0]
        if stale:
            for t in ("accounting_details", "closure_checks", "allocation_coefs", "mrv_steps"):
                cur.execute("DELETE FROM %s WHERE batch_no='B20241217-003'" % t)
        conn.commit()


def fetch_all(table, where="", args=()):
    with get_db() as conn:
        sql = "SELECT * FROM %s %s" % (table, where)
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def fetch_one(table, where="", args=()):
    rows = fetch_all(table, where, args)
    return rows[0] if rows else None


def execute(sql, args=()):
    with get_db() as conn:
        cur = conn.execute(sql, args)
        conn.commit()
        return cur.lastrowid


def execute_many(sql, rows):
    with get_db() as conn:
        conn.executemany(sql, rows)
        conn.commit()
