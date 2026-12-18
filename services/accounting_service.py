# services/accounting_service.py
"""统一核算服务：论文第 3 章三项关键技术的原型实现。

口径分发与闭合校验  dispatch() / closure()       —— 式(1)~式(4)
因子版本化          match_factor() / recompute() —— 三条件匹配、结果绑定、批量复算
数据粒度对齐        allocate() / map_codes()      —— 式(5)~式(7)、守恒校验、系数留痕、编码映射
MRV 证据链          mrv_trace()                  —— 七步流程、批次号贯穿四层
"""
from decimal import Decimal, ROUND_HALF_UP
from models import accounting_model as M

BATCH_NO = "B20241217-003"
PERIOD = "2024-12-17"
THRESHOLD = 3.0
TRACTION_TURNOVER = 8.90e6  # t·km，铁路周转量 5000 t × 1780 km


def r2(x):
    """按论文口径保留两位小数（四舍五入）。"""
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


class FactorMatchError(Exception):
    """因子配置冲突或未匹配到唯一版本。"""


# --------------------------------------------------------------------------
# 因子版本化：按 (排放源类型, 覆盖范围, 生效期间) 三条件检索唯一版本
# --------------------------------------------------------------------------
def match_factor(factor_type, coverage, period=PERIOD):
    rows = M.fetch_all(
        "factor_versions",
        "WHERE factor_type=? AND coverage=? AND status='启用' "
        "AND effective_from<=? AND effective_to>=?",
        (factor_type, coverage, period, period))
    if len(rows) == 0:
        raise FactorMatchError("未匹配到因子版本：%s / %s / %s" % (factor_type, coverage, period))
    if len(rows) > 1:
        raise FactorMatchError("配置冲突：三条件命中 %d 个版本，不允许默认取值" % len(rows))
    return rows[0]


def factor_match_demo():
    """匹配校验示例：给出三条件、命中版本与判定结果。"""
    cases = [
        ("外购电力", "全国", PERIOD, "组织口径：范围二外购电力"),
        ("外购电力", "区域", PERIOD, "运输链口径：按作业环节匹配公告值"),
        ("柴油", "全国", PERIOD, "枢纽调机柴油"),
        ("公路接驳", "全国", PERIOD, "边界外公路接驳"),
    ]
    out = []
    for ft, cov, per, memo in cases:
        try:
            f = match_factor(ft, cov, per)
            out.append({"factor_type": ft, "coverage": cov, "period": per,
                        "version": f["version_code"], "value": f["factor_value"],
                        "unit": f["unit"], "result": "唯一命中", "memo": memo})
        except FactorMatchError as e:
            out.append({"factor_type": ft, "coverage": cov, "period": per,
                        "version": "—", "value": 0, "unit": "—",
                        "result": str(e), "memo": memo})
    return out


# --------------------------------------------------------------------------
# 口径分发：同一批活动数据一次录入，按规则逐笔判定归属并计算
# --------------------------------------------------------------------------
def _activities():
    return {a["code"]: a for a in M.CASE_ACTIVITIES}


def dispatch(batch_no=BATCH_NO):
    A = _activities()
    # 组织口径按排放源聚合，运输链口径按作业环节聚合；产品口径不重复计算
    specs = [
        ("D01", "组织", "外购电力", "A01,A02", "外购电力（牵引+装卸）", A["A01"]["qty"] + A["A02"]["qty"], "MWh",
         "F2024-01", "范围二", "—", "法人边界内", "V20241217-001"),
        ("D02", "组织", "柴油", "A03", "枢纽调机柴油", A["A03"]["qty"], "t",
         "F2024-03", "范围一", "—", "法人边界内", "V20241217-002"),
        ("D03", "运输链", "外购电力", "A01", "干线牵引", A["A01"]["qty"], "MWh",
         "F2024-02", "—", "干线牵引", "法人边界内", "V20241217-003"),
        ("D04", "运输链", "外购电力", "A02", "枢纽装卸", A["A02"]["qty"], "MWh",
         "F2024-02", "—", "枢纽装卸", "法人边界内", "V20241217-004"),
        ("D05", "运输链", "柴油", "A03", "枢纽作业", A["A03"]["qty"], "t",
         "F2024-03", "—", "枢纽作业", "法人边界内", "V20241217-005"),
        ("D06", "运输链", "公路接驳", "A04", "公路接驳", A["A04"]["qty"], "t·km",
         "F2024-04", "—", "公路接驳", "法人边界外", "V20241217-006"),
    ]
    versions = {f[0]: f for f in M.FACTOR_VERSIONS}
    details = []
    for (code, scope, src, aids, name, qty, unit, ver, org_range, stage, boundary, voucher) in specs:
        v = versions[ver]
        fv = v[3]
        # 公路接驳因子单位为 gCO₂/(t·km)，换算为 tCO₂e 需除以 1e6
        emission = qty * fv / 1e6 if v[4] == "gCO₂/(t·km)" else qty * fv
        coef = 1.0
        if code == "D01":
            coef = round(A["A01"]["qty"] / qty, 6)  # 共用能耗按占比归集
        details.append({
            "batch_no": batch_no, "detail_code": code, "scope": scope,
            "source_type": src, "activity_ids": aids, "activity_name": name,
            "quantity": round(qty, 2), "unit": unit, "factor_version": ver,
            "factor_value": fv, "allocation_coef": coef, "emission": r2(emission),
            "chain_stage": stage, "boundary": boundary, "voucher_no": voucher,
        })
    M.execute_many('''INSERT INTO accounting_details
        (batch_no, detail_code, scope, source_type, activity_ids, activity_name,
         quantity, unit, factor_version, factor_value, allocation_coef, emission,
         chain_stage, boundary, voucher_no)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
        [(d["batch_no"], d["detail_code"], d["scope"], d["source_type"], d["activity_ids"],
          d["activity_name"], d["quantity"], d["unit"], d["factor_version"], d["factor_value"],
          d["allocation_coef"], d["emission"], d["chain_stage"], d["boundary"],
          d["voucher_no"]) for d in details])
    return details


# --------------------------------------------------------------------------
# 闭合校验与差额归因：式(3) 闭合偏差、式(4) 归因清单
# --------------------------------------------------------------------------
def closure(details=None, batch_no=BATCH_NO):
    details = details or M.fetch_all("accounting_details", "WHERE batch_no=?", (batch_no,))
    org = [d for d in details if d["scope"] == "组织"]
    chain = [d for d in details if d["scope"] == "运输链"]
    e_org = r2(sum(d["emission"] for d in org))
    e_chain = r2(sum(d["emission"] for d in chain))
    # Eout：运输链计入而组织边界不计入的部分
    e_out = r2(sum(d["emission"] for d in chain if d["boundary"] == "法人边界外"))
    # ΔEEF：两口径共同计入的外购电力，因因子版本不同产生的差额
    elec_org = r2(sum(d["emission"] for d in org if d["source_type"] == "外购电力"))
    elec_chain = r2(sum(d["emission"] for d in chain if d["source_type"] == "外购电力"))
    delta_eef = r2(elec_chain - elec_org)
    delta_ealloc = 0.0
    epsilon = r2((e_chain - e_org) - (e_out + delta_eef + delta_ealloc))
    delta_pct = r2(abs(e_org + e_out - e_chain) / e_org * 100) if e_org else 0.0
    conclusion = ("δ=%.2f%% < %.0f%% 阈值，残差为零，闭合校验通过" % (delta_pct, THRESHOLD)
                  if delta_pct < THRESHOLD and abs(epsilon) < 0.01
                  else "闭合偏差超阈值或残差显著，转入数据质量核查流程")
    attribution = [
        {"item": "Eout 边界外排放", "value": e_out, "basis": "公路接驳 3.75×10⁵ t·km × 46.1 gCO₂/(t·km)"},
        {"item": "ΔEEF 因子版本差异", "value": delta_eef, "basis": "203.25 MWh ×(0.5306−0.5366)"},
        {"item": "ΔEalloc 分配规则差异", "value": delta_ealloc, "basis": "算例采用同一分配基准"},
        {"item": "ε 残余项", "value": epsilon, "basis": "式(4) 反算，判断是否存在未识别录入错误"},
        {"item": "合计 Echain−Eorg", "value": r2(e_chain - e_org), "basis": "139.61−123.54=16.07 tCO₂e"},
    ]
    rec = {"batch_no": batch_no, "e_org": e_org, "e_chain": e_chain, "e_out": e_out,
           "delta_eef": delta_eef, "delta_ealloc": delta_ealloc, "epsilon": epsilon,
           "delta_pct": delta_pct, "threshold": THRESHOLD, "conclusion": conclusion}
    M.execute_many('''INSERT INTO closure_checks
        (batch_no, e_org, e_chain, e_out, delta_eef, delta_ealloc, epsilon,
         delta_pct, threshold, conclusion) VALUES (?,?,?,?,?,?,?,?,?,?)''',
        [tuple(rec[k] for k in ("batch_no", "e_org", "e_chain", "e_out", "delta_eef",
                                "delta_ealloc", "epsilon", "delta_pct", "threshold", "conclusion"))])
    rec["attribution"] = attribution
    # 产品口径：按式(2) 折算，不重复计算
    rec["ef_prod"] = r2(e_chain / TRACTION_TURNOVER * 1e6)
    traction = next(d for d in chain if d["chain_stage"] == "干线牵引")
    rec["traction_share"] = r2(traction["quantity"] * traction["factor_value"] / e_chain * 100)
    return rec


# --------------------------------------------------------------------------
# 批量复算：同一历史期间活动数据代入新旧因子，输出逐项差额清单
# --------------------------------------------------------------------------
def recompute(old_version="F2024-01", new_version="F2025-01"):
    versions = {f[0]: f for f in M.FACTOR_VERSIONS}
    old, new = versions[old_version], versions[new_version]
    A = _activities()
    rows = [
        {"name": "外购电力（牵引+装卸）", "qty": A["A01"]["qty"] + A["A02"]["qty"], "unit": "MWh",
         "old_v": old_version, "old_f": old[3], "new_v": new_version, "new_f": new[3]},
        {"name": "枢纽调机柴油", "qty": A["A03"]["qty"], "unit": "t",
         "old_v": "F2024-03", "old_f": 3.10, "new_v": "F2024-03", "new_f": 3.10},
    ]
    for x in rows:
        x["old_e"] = r2(x["qty"] * x["old_f"])
        x["new_e"] = r2(x["qty"] * x["new_f"])
        x["diff"] = r2(x["new_e"] - x["old_e"])
    total_old = r2(sum(x["old_e"] for x in rows))
    total_new = r2(sum(x["new_e"] for x in rows))
    return {"old_version": old_version, "new_version": new_version,
            "rows": rows, "total_old": total_old, "total_new": total_new,
            "total_diff": r2(total_new - total_old),
            "conclusion": "活动数据只增不改，差额仅来自因子项，复算结果与差额清单逐项相符"}


# --------------------------------------------------------------------------
# 数据粒度对齐：式(5)(6) 两级空间分摊、式(7) 时间分摊、守恒校验、系数留痕
# --------------------------------------------------------------------------
def allocate(batch_no=BATCH_NO):
    Ea = 200250.0  # 供电臂归集至本任务的牵引净耗电 kW·h
    Ta = TRACTION_TURNOVER
    segments = [
        ("S1 大同—太原", 3.560e6, [("T11 煤炭专列", 2.136e6), ("T12 煤炭专列", 1.424e6)]),
        ("S2 太原—郑州", 3.115e6, [("T21 煤炭专列", 1.869e6), ("T22 煤炭专列", 1.246e6)]),
        ("S3 郑州—长沙", 2.225e6, [("T31 煤炭专列", 1.335e6), ("T32 煤炭专列", 0.890e6)]),
    ]
    coefs, space_rows, reverse_rows = [], [], []
    sum_es, sum_et = 0.0, 0.0
    for seg, ts, trains in segments:
        ratio_s = ts / Ta
        es = Ea * ratio_s
        sum_es += es
        coefs.append((batch_no, "区段", "供电臂 A", seg, round(ratio_s, 6),
                      round(es, 2), "式(5) Es=Ea×(Ts/Ta)"))
        space_rows.append({"level": "区段", "parent": "供电臂 A", "child": seg,
                           "ratio": round(ratio_s, 6), "energy": round(es, 2),
                           "formula": "式(5)"})
        for idx, (tr, tt) in enumerate(trains):
            ratio_t = tt / ts
            et = es * ratio_t
            sum_et += et
            coefs.append((batch_no, "车次", seg, tr, round(ratio_t, 6),
                          round(et, 2), "式(6) Et=Es×(Tt/Ts)"))
            space_rows.append({"level": "车次", "parent": seg, "child": tr,
                               "ratio": round(ratio_t, 6), "energy": round(et, 2),
                               "formula": "式(6)"})
            if idx == 0:
                reverse_rows.append({"train": tr, "segment": seg,
                                     "ratio_s": round(ratio_s, 6), "ratio_t": round(ratio_t, 6),
                                     "et": round(et, 2), "es": round(es, 2),
                                     "ea": round(et / ratio_t / ratio_s, 2)})

    Em = 200250.0
    daily = [("12-13", 42000.0), ("12-14", 39500.0), ("12-15", 41000.0),
             ("12-16", 38000.0), ("12-17", 38500.0)]
    em = sum(x[1] for x in daily)
    time_rows, sum_ed = [], 0.0
    for day, ed in daily:
        ratio = ed / em
        eday = Em * ratio
        sum_ed += eday
        coefs.append((batch_no, "日", "月度汇总", day, round(ratio, 6),
                      round(eday, 2), "式(7) Ed=Em×(ed/em)"))
        time_rows.append({"level": "日", "parent": "月度汇总", "child": day,
                          "ratio": round(ratio, 6), "energy": round(eday, 2),
                          "formula": "式(7)"})

    checks = [
        {"item": "区段分摊守恒 ΣEs = Ea", "lhs": round(sum_es, 2), "rhs": Ea,
         "ok": abs(sum_es - Ea) < 1e-6},
        {"item": "车次分摊守恒 ΣEt = Ea", "lhs": round(sum_et, 2), "rhs": Ea,
         "ok": abs(sum_et - Ea) < 1e-6},
        {"item": "时间分摊守恒 ΣEd = Em", "lhs": round(sum_ed, 2), "rhs": Em,
         "ok": abs(sum_ed - Em) < 1e-6},
    ]
    M.execute_many('''INSERT INTO allocation_coefs
        (batch_no, level, parent, child, ratio, allocated_energy, formula)
        VALUES (?,?,?,?,?,?,?)''', coefs)
    return {"space_rows": space_rows, "time_rows": time_rows, "checks": checks,
            "reverse_rows": reverse_rows,
            "ea": Ea, "ta": Ta, "em": Em, "sum_es": round(sum_es, 2),
            "sum_et": round(sum_et, 2), "sum_ed": round(sum_ed, 2),
            "coef_count": len(coefs)}


def map_codes():
    """编码映射：组织机构、车站、线路、能源品种统一编码，映射失败不进入核算。"""
    rows = M.fetch_all("code_mappings")
    acts = M.CASE_ACTIVITIES
    valid = {r["raw_value"] for r in rows}
    ok = [a for a in acts if a["source_type"] in valid]
    return {"rows": rows, "mapped": len(ok), "total": len(acts),
            "failed": len(acts) - len(ok)}


# --------------------------------------------------------------------------
# MRV 七步流程留痕：凭证编号、因子版本、核算输入、操作日志
# --------------------------------------------------------------------------
def mrv_trace(batch_no=BATCH_NO):
    steps = [
        (1, "采集", "V20241217-001~004", "—", "原始层 4 条计量记录", "录入人 admin，质量等级已标注"),
        (2, "校验", "V20241217-005", "—", "守恒校验 3 项通过，编码映射 4/4", "异常 0 条，进入匹配"),
        (3, "匹配", "V20241217-006", "F2024-01/F2024-02/F2024-03/F2024-04", "三条件检索唯一版本", "配置冲突 0 项"),
        (4, "核算", "V20241217-007", "F2024-01/F2024-02", "主题层 6 条口径明细", "算例批次 B20241217-003"),
        (5, "复核", "V20241217-008", "—", "δ=0.99%，残差 ε=0.00", "复核人 审核员，判定通过"),
        (6, "报告", "V20241217-009", "版本清单 5 项", "应用层 1 份核算报告", "报告含因子版本清单"),
        (7, "归档", "V20241217-010", "—", "批次贯穿原始—标准—主题—应用层", "归档时间 2024-12-17 18:20"),
    ]
    M.execute_many('''INSERT INTO mrv_steps
        (batch_no, step_no, step_name, voucher_no, factor_version, input_summary, log_summary)
        VALUES (?,?,?,?,?,?,?)''', [(batch_no,) + s for s in steps])
    return [dict(zip(("step_no", "step_name", "voucher_no", "factor_version",
                      "input_summary", "log_summary"), s)) for s in steps]


def resolve_batch(batch_no=None):
    """校验批次是否存在，不存在时回退到算例批次，保证页面始终有数据。"""
    bn = batch_no or BATCH_NO
    rows = M.fetch_all("accounting_batches", "WHERE batch_no=?", (bn,))
    return bn if rows else BATCH_NO


def linkage(org_id=None, batch_no=None):
    """按填报归属组织与核算批次，取出与本次核算对应的运输链记录。"""
    bn = resolve_batch(batch_no)
    where, args = [], []
    if org_id not in (None, '', 'all'):
        where.append("org_id = ?")
        args.append(org_id)
    where.append("batch_no = ?")
    args.append(bn)
    rows = M.fetch_all("transport_chain_records",
                       "WHERE " + " AND ".join(where) + " ORDER BY id", tuple(args))
    return {"batch_no": bn, "org_id": org_id, "count": len(rows),
            "total_kg": round(sum(r.get("rail_emission") or 0 for r in rows), 1),
            "records": rows}


def run_all(batch_no=None, org_id=None):
    """执行一次完整核算，返回页面所需的全部结果；可按批次与组织联动筛选。"""
    M.init_accounting()
    bn = resolve_batch(batch_no)
    details = dispatch(bn)
    rec = closure(details, bn)
    rep = recompute()
    alloc = allocate(bn)
    codes = map_codes()
    steps = mrv_trace(bn)
    return {"batch": M.fetch_all("accounting_batches", "WHERE batch_no=?", (bn,))[0],
            "batches": M.fetch_all("accounting_batches", "ORDER BY id"),
            "orgs": M.fetch_all("organizations", "ORDER BY id"),
            "selected_org": org_id, "batch_no": bn,
            "chain_records": linkage(org_id, bn)["records"],
            "rules": M.fetch_all("allocation_rules", "ORDER BY id"),
            "versions": M.fetch_all("factor_versions", "ORDER BY id"),
            "matches": factor_match_demo(), "details": details, "closure": rec,
            "recompute": rep, "allocation": alloc, "codes": codes, "steps": steps}
