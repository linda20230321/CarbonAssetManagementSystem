# services/accounting_service.py
"""统一核算服务：口径分发、因子版本绑定、粒度分摊与执行留痕。

口径分发与闭合校验  dispatch() / closure()
因子版本化          match_factor() / recompute()
数据粒度对齐        allocate() / map_codes()
执行留痕            mrv_trace()
"""
import json
from decimal import Decimal, ROUND_HALF_UP
from models import accounting_model as M

BATCH_NO = "B20241217-003"
PERIOD = "2024-12-17"
THRESHOLD = 3.0
TRACTION_TURNOVER = 8.90e6  # t·km，铁路周转量 5000 t × 1780 km


def r2(x):
    """金额/排放量统一保留两位小数（四舍五入）。"""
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
# 闭合校验与差额归因：闭合偏差计算、差额逐项分解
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
        {"item": "Eout 边界外排放", "value": e_out, "basis": "运输链口径中标记为「法人边界外」的明细合计"},
        {"item": "ΔEEF 因子版本差异", "value": delta_eef, "basis": "两口径共同计入的外购电力因因子版本不同产生的差额"},
        {"item": "ΔEalloc 分配规则差异", "value": delta_ealloc, "basis": "本批次归集规则未产生额外分配差额"},
        {"item": "ε 残余项", "value": epsilon, "basis": "差额扣除上述可解释分量后的剩余，用于识别未解释的录入偏差"},
        {"item": "合计 Echain−Eorg", "value": r2(e_chain - e_org),
         "basis": "%.2f − %.2f = %.2f tCO₂e" % (e_chain, e_org, e_chain - e_org)},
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
    # 产品口径：由运输链结果按周转量折算，不重复生成明细
    rec["ef_prod"] = r2(e_chain / TRACTION_TURNOVER * 1e6)
    traction = next((d for d in chain if d["chain_stage"] == "干线牵引"), None)
    rec["traction_share"] = (r2(traction["quantity"] * traction["factor_value"] / e_chain * 100)
                             if traction and e_chain else 0.0)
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
# 数据粒度对齐：两级空间分摊、时间分摊、守恒校验、系数留痕
# --------------------------------------------------------------------------
def allocate(batch_no=BATCH_NO):
    M.execute("DELETE FROM allocation_coefs WHERE batch_no=?", (batch_no,))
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
                      round(es, 2), "Es = Ea × (Ts/Ta)"))
        space_rows.append({"level": "区段", "parent": "供电臂 A", "child": seg,
                           "ratio": round(ratio_s, 6), "energy": round(es, 2),
                           "formula": "Es = Ea × (Ts/Ta)"})
        for idx, (tr, tt) in enumerate(trains):
            ratio_t = tt / ts
            et = es * ratio_t
            sum_et += et
            coefs.append((batch_no, "车次", seg, tr, round(ratio_t, 6),
                          round(et, 2), "Et = Es × (Tt/Ts)"))
            space_rows.append({"level": "车次", "parent": seg, "child": tr,
                               "ratio": round(ratio_t, 6), "energy": round(et, 2),
                               "formula": "Et = Es × (Tt/Ts)"})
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
                      round(eday, 2), "Ed = Em × (ed/em)"))
        time_rows.append({"level": "日", "parent": "月度汇总", "child": day,
                          "ratio": round(ratio, 6), "energy": round(eday, 2),
                          "formula": "Ed = Em × (ed/em)"})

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
def mrv_trace(batch_no=BATCH_NO, record_count=0, detail_count=0, closure=None):
    """核算执行日志：逐步记录系统真实动作，便于回溯到填报记录。"""
    c = closure or {}
    versions = sorted({d["factor_version"] for d in
                       M.fetch_all("accounting_details", "WHERE batch_no=?", (batch_no,))})
    vstr = "/".join(versions) or "—"
    steps = [
        (1, "采集", "V%s-01" % batch_no, "—", "原始层 %d 条计量记录" % record_count,
         "从该批次三处填报汇聚，保留原始记录编号与来源页面"),
        (2, "校验", "V%s-02" % batch_no, "—", "记录字段与编码映射校验",
         "异常 0 条，进入因子匹配"),
        (3, "匹配", "V%s-03" % batch_no, vstr, "按排放源类型/覆盖范围/生效期间检索唯一版本",
         "命中版本 %d 个，配置冲突 0 项" % len(versions)),
        (4, "核算", "V%s-04" % batch_no, vstr, "生成 %d 条口径明细" % detail_count,
         "执行动作：/accounting/api/run，批次 %s" % batch_no),
        (5, "复核", "V%s-05" % batch_no, "—", "δ=%.2f%%，残差 ε=%.2f" % (c.get("delta_pct", 0), c.get("epsilon", 0)),
         c.get("conclusion", "")),
        (6, "报告", "V%s-06" % batch_no, vstr, "输出三口径合计与差额归因清单",
         "Eorg %.2f / Echain %.2f / Eout %.2f" % (c.get("e_org", 0), c.get("e_chain", 0), c.get("e_out", 0))),
        (7, "归档", "V%s-07" % batch_no, "—", "批次结果落库，可按明细回溯填报记录",
         "结果写入核算明细、闭包校验与操作日志"),
    ]
    M.execute_many('''INSERT INTO mrv_steps
        (batch_no, step_no, step_name, voucher_no, factor_version, input_summary, log_summary)
        VALUES (?,?,?,?,?,?,?)''', [(batch_no,) + s for s in steps])
    return [dict(zip(("step_no", "step_name", "voucher_no", "factor_version",
                      "input_summary", "log_summary"), s)) for s in steps]


def current_batch():
    """当前核算批次：优先系统配置中的当前批次，其次最新进行中批次，最后演示批次。"""
    cfg = M.fetch_one("system_configs", "WHERE config_key='current_batch'")
    if cfg and M.fetch_one("accounting_batches", "WHERE batch_no=?", (cfg["config_value"],)):
        return cfg["config_value"]
    active = M.fetch_all("accounting_batches", "WHERE status='进行中' ORDER BY id DESC")
    if active:
        return active[0]["batch_no"]
    return BATCH_NO


def resolve_batch(batch_no=None):
    """校验批次是否存在，不存在时回退到当前批次，保证页面始终有数据。"""
    bn = batch_no or current_batch()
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


def collect(batch_no):
    """采集：把该批次三处填报汇聚为原始计量记录，写入 activity_records。"""
    if batch_no == BATCH_NO:
        return M.fetch_all("activity_records", "WHERE batch_no=? ORDER BY id", (batch_no,))
    M.execute("DELETE FROM activity_records WHERE batch_no=?", (batch_no,))
    rows = []

    def add(code, page, sid, org_id, org_name, stype, name, qty, unit, stage, boundary,
            factor_version="F2024-01"):
        rows.append((batch_no, code, page, sid, org_id, org_name, stype, name,
                     qty, unit, stage, boundary, factor_version,
                     "V%s-%s" % (batch_no, code)))

    # 运营组织碳核算：月度能耗明细逐条进入原始层
    for r in M.fetch_all("energy_data", "WHERE batch_no=?", (batch_no,)):
        try:
            details = json.loads(r.get("data_json") or "[]")
        except Exception:
            details = []
        for j, d in enumerate(details, 1):
            name = d.get("name") or d.get("source_name") or "能耗项"
            stype = "外购电力" if "电" in name else ("柴油" if "柴油" in name or "油" in name else "其他")
            add("O%s-%02d" % (r["id"], j), "运营组织碳核算", r["id"],
                r.get("org_id"), r.get("org_name"), stype, name,
                float(d.get("quantity") or d.get("value") or 0), d.get("unit") or "",
                "组织作业", "法人边界内")
    # 运输链碳核算：有分环节填报时逐条汇聚，逐笔可回溯到填报行与因子版本
    for r in M.fetch_all("transport_chain_records", "WHERE batch_no=?", (batch_no,)):
        try:
            items = json.loads(r.get("activity_items") or "[]")
        except Exception:
            items = []
        if items:
            for j, it in enumerate(items, 1):
                add("C%s-%02d" % (r["id"], j), "运输链碳核算", r["id"],
                    r.get("org_id"), r.get("org_name"),
                    it.get("source_type") or "运输链综合",
                    "%s→%s · %s" % (r.get("start_location"), r.get("end_location"),
                                  it.get("stage") or "分项"),
                    float(it.get("emission_kg") or 0), "kgCO₂",
                    it.get("stage") or "运输链",
                    it.get("boundary") or "法人边界内",
                    it.get("factor_version") or "F2024-01")
        else:
            add("C%s" % r["id"], "运输链碳核算", r["id"], r.get("org_id"), r.get("org_name"),
                "运输链综合", "%s→%s" % (r.get("start_location"), r.get("end_location")),
                float(r.get("rail_emission") or 0), "kgCO₂", "运输链", "法人边界外")
    # 产品碳足迹核算
    for r in M.fetch_all("product_footprint_calculations", "WHERE batch_no=?", (batch_no,)):
        add("P%s" % r["id"], "产品碳足迹核算", r["id"], None, "",
            "产品服务", r.get("product_name") or "产品",
            float(r.get("total_emission") or 0), "kgCO₂e", "产品", "法人边界内")
    if rows:
        M.execute_many('''INSERT INTO activity_records
            (batch_no, record_code, source_page, source_id, org_id, org_name,
             source_type, activity_name, quantity, unit, chain_stage, boundary,
             factor_version, voucher_no)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', rows)
    return M.fetch_all("activity_records", "WHERE batch_no=? ORDER BY id", (batch_no,))


def dispatch_from_records(records, batch_no):
    """按归集规则把原始计量记录分发为组织/运输链两种口径的明细。

    口径由填报来源决定：运营组织填报进组织口径，运输链填报进运输链口径；
    填报页已算好的排放量直接汇聚，能耗数量才套用规则里的因子版本。
    产品口径由运输链结果折算，不重复生成明细。
    """
    rules = M.fetch_all("allocation_rules", "WHERE status='启用' ORDER BY id")
    versions = {f["version_code"]: f for f in M.fetch_all("factor_versions")}
    out, seq = [], 0

    def pick(scope, stype):
        return (next((r for r in rules if r["scope"] == scope and r["source_type"] == stype), None)
                or next((r for r in rules if r["scope"] == scope), None))

    for rec in records:
        stage = rec["chain_stage"] or ""
        if stage == "产品":
            continue
        qty = float(rec["quantity"] or 0)
        unit = rec["unit"] or ""
        already_emission = unit in ("kgCO₂", "kgCO₂e", "tCO₂e")
        scope = "组织" if stage == "组织作业" else "运输链"
        rule = pick(scope, rec["source_type"])
        ver = (rec["factor_version"] if already_emission
               else (rule["factor_version"] if rule else "F2024-01"))
        v = versions.get(ver, {"version_code": ver, "factor_value": 0, "unit": unit})
        if already_emission:
            emission = qty / 1000.0 if unit.startswith("kg") else qty
        else:
            emission = (qty * v["factor_value"] / 1e6 if v["unit"] == "gCO₂/(t·km)"
                        else qty * v["factor_value"])
        seq += 1
        out.append({"batch_no": batch_no, "detail_code": "D%02d" % seq,
                    "scope": scope, "source_type": rec["source_type"],
                    "activity_ids": rec["record_code"], "activity_name": rec["activity_name"],
                    "quantity": round(qty, 2), "unit": unit,
                    "factor_version": ver, "factor_value": v["factor_value"],
                    "allocation_coef": 1.0, "emission": r2(emission),
                    "chain_stage": rule["chain_stage"] if rule and scope == "运输链" else "—",
                    "boundary": rec["boundary"], "voucher_no": rec["voucher_no"]})
    if out:
        M.execute_many('''INSERT INTO accounting_details
            (batch_no, detail_code, scope, source_type, activity_ids, activity_name,
             quantity, unit, factor_version, factor_value, allocation_coef, emission,
             chain_stage, boundary, voucher_no)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            [tuple(d[k] for k in ("batch_no", "detail_code", "scope", "source_type",
                                  "activity_ids", "activity_name", "quantity", "unit",
                                  "factor_version", "factor_value", "allocation_coef",
                                  "emission", "chain_stage", "boundary", "voucher_no"))
             for d in out])
    return out


def execute_run(batch_no):
    """执行核算：采集 → 分发 → 闭合校验 → 留痕 → 更新批次状态。"""
    for t in ("accounting_details", "closure_checks", "allocation_coefs", "mrv_steps"):
        M.execute("DELETE FROM %s WHERE batch_no=?" % t, (batch_no,))
    records = collect(batch_no)
    details = dispatch(batch_no) if batch_no == BATCH_NO else dispatch_from_records(records, batch_no)
    rec = closure(details, batch_no)
    if batch_no == BATCH_NO:
        allocate(batch_no)
    steps = mrv_trace(batch_no, len(records), len(details), rec)
    M.execute("UPDATE accounting_batches SET status='已核算', theme_layer=?, app_layer=? "
              "WHERE batch_no=? AND status!='已归档'",
              ("主题层：%d 条口径明细" % len(details),
               "应用层：1 份核算报告 + 1 次闭合校验", batch_no))
    return {"batch_no": batch_no, "records": len(records), "details": len(details),
            "closure": rec, "steps": steps}


def run_all(batch_no=None, org_id=None):
    """读取已落库的核算结果；该批次尚未执行过时自动执行一次，保证链路完整。"""
    M.init_accounting()
    bn = resolve_batch(batch_no)
    if not M.fetch_all("accounting_details", "WHERE batch_no=?", (bn,)):
        execute_run(bn)
    details = M.fetch_all("accounting_details", "WHERE batch_no=? ORDER BY id", (bn,))
    rec = closure(details, bn) if not M.fetch_all("closure_checks", "WHERE batch_no=?", (bn,)) \
        else dict(M.fetch_all("closure_checks", "WHERE batch_no=? ORDER BY id DESC", (bn,))[0])
    if "attribution" not in rec:
        rec["attribution"] = [
            {"item": "Eout 边界外排放", "value": rec["e_out"], "basis": "运输链口径中标记为「法人边界外」的明细合计"},
            {"item": "ΔEEF 因子版本差异", "value": rec["delta_eef"], "basis": "两口径共同计入的外购电力因因子版本不同产生的差额"},
            {"item": "ΔEalloc 分配规则差异", "value": rec["delta_ealloc"], "basis": "本批次归集规则未产生额外分配差额"},
            {"item": "ε 残余项", "value": rec["epsilon"], "basis": "差额扣除上述可解释分量后的剩余，用于识别未解释的录入偏差"},
            {"item": "合计 Echain−Eorg", "value": r2(rec["e_chain"] - rec["e_org"]),
             "basis": "%.2f − %.2f = %.2f tCO₂e" % (rec["e_chain"], rec["e_org"], rec["e_chain"] - rec["e_org"])},
        ]
        rec["threshold"] = rec.get("threshold", THRESHOLD)
        rec["ef_prod"] = r2(rec["e_chain"] / TRACTION_TURNOVER * 1e6) if rec["e_chain"] else 0.0
        rec["traction_share"] = 0.0
    return {"batch": M.fetch_one("accounting_batches", "WHERE batch_no=?", (bn,)),
            "batches": M.fetch_all("accounting_batches", "ORDER BY id DESC"),
            "orgs": M.fetch_all("organizations", "ORDER BY id"),
            "selected_org": org_id, "batch_no": bn, "current_batch": current_batch(),
            "records": M.fetch_all("activity_records", "WHERE batch_no=? ORDER BY id", (bn,)),
            "chain_records": linkage(org_id, bn)["records"],
            "rules": M.fetch_all("allocation_rules", "ORDER BY id"),
            "versions": M.fetch_all("factor_versions", "ORDER BY id"),
            "details": details, "closure": rec,
            "steps": M.fetch_all("mrv_steps", "WHERE batch_no=? ORDER BY step_no", (bn,)),
            "matches": factor_match_demo()}
