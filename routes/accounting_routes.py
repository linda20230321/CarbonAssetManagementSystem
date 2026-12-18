# routes/accounting_routes.py
"""统一核算服务路由：三项关键技术的原型实现界面与接口。"""
from flask import Blueprint, render_template, session, redirect, url_for, request, jsonify
from services import accounting_service as S

accounting_bp = Blueprint('accounting', __name__, url_prefix='/accounting')

VIEWS = {
    "rules": "口径规则与分发",
    "closure": "闭合校验与归因",
    "recompute": "因子匹配与复算",
    "allocation": "数据粒度对齐",
}


def _ctx():
    """按请求中的核算批次与填报归属组织生成核算上下文。"""
    return S.run_all(request.args.get('batch'), request.args.get('org_id'))


@accounting_bp.route('')
@accounting_bp.route('/')
def console():
    if not session.get('user_id'):
        return redirect(url_for('auth.login_page'))
    view = request.args.get('view', 'rules')
    if view not in VIEWS:
        view = 'rules'
    ctx = _ctx()
    return render_template('accounting.html', view=view, views=VIEWS,
                           title=VIEWS[view], **ctx)


@accounting_bp.route('/api/meta')
def api_meta():
    """下拉选项：核算批次与组织机构。"""
    ctx = _ctx()
    return jsonify({"batches": ctx["batches"], "orgs": ctx["orgs"],
                    "batch_no": ctx["batch_no"], "selected_org": ctx["selected_org"]})


@accounting_bp.route('/api/linkage')
def api_linkage():
    """按归属组织与核算批次，返回与该次核算对应的运输链记录及闭合校验结论。"""
    ctx = _ctx()
    link = S.linkage(request.args.get('org_id'), ctx["batch_no"])
    return jsonify({"linkage": link, "closure": ctx["closure"]})


@accounting_bp.route('/api/rules')
def api_rules():
    return jsonify(_ctx()["rules"])


@accounting_bp.route('/api/details')
def api_details():
    return jsonify(_ctx()["details"])


@accounting_bp.route('/api/closure')
def api_closure():
    return jsonify(_ctx()["closure"])


@accounting_bp.route('/api/recompute')
def api_recompute():
    return jsonify(_ctx()["recompute"])


@accounting_bp.route('/api/allocation')
def api_allocation():
    return jsonify(_ctx()["allocation"])


@accounting_bp.route('/api/mrv')
def api_mrv():
    return jsonify(_ctx()["steps"])


@accounting_bp.route('/api/factor_match')
def api_factor_match():
    return jsonify(S.factor_match_demo())
