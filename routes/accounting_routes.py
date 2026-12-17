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


@accounting_bp.route('')
@accounting_bp.route('/')
def console():
    if not session.get('user_id'):
        return redirect(url_for('auth.login_page'))
    view = request.args.get('view', 'rules')
    if view not in VIEWS:
        view = 'rules'
    ctx = S.run_all()
    return render_template('accounting.html', view=view, views=VIEWS,
                           title=VIEWS[view], **ctx)


@accounting_bp.route('/api/rules')
def api_rules():
    return jsonify(S.run_all()["rules"])


@accounting_bp.route('/api/details')
def api_details():
    return jsonify(S.run_all()["details"])


@accounting_bp.route('/api/closure')
def api_closure():
    return jsonify(S.run_all()["closure"])


@accounting_bp.route('/api/recompute')
def api_recompute():
    return jsonify(S.run_all()["recompute"])


@accounting_bp.route('/api/allocation')
def api_allocation():
    return jsonify(S.run_all()["allocation"])


@accounting_bp.route('/api/mrv')
def api_mrv():
    return jsonify(S.run_all()["steps"])


@accounting_bp.route('/api/factor_match')
def api_factor_match():
    return jsonify(S.factor_match_demo())
