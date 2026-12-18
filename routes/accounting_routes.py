# routes/accounting_routes.py
"""核算任务管理与统一核算服务：批次入口、填报汇聚、执行核算、结果追溯。"""
from datetime import datetime
from flask import Blueprint, render_template, session, redirect, url_for, request, jsonify
from services import accounting_service as S
from models import accounting_model as M

accounting_bp = Blueprint('accounting', __name__, url_prefix='/accounting')

VIEWS = {
    "records": "原始计量记录",
    "details": "核算明细",
    "result": "结果与校验",
}


def _ctx():
    return S.run_all(request.args.get('batch'), request.args.get('org_id'))


@accounting_bp.route('/tasks')
def tasks_page():
    if not session.get('user_id'):
        return redirect(url_for('auth.login_page'))
    return render_template('accounting_tasks.html')


@accounting_bp.route('/api/tasks', methods=['GET'])
def api_tasks():
    return jsonify({"batches": M.fetch_all("accounting_batches", "ORDER BY id DESC"),
                    "orgs": M.fetch_all("organizations", "ORDER BY id"),
                    "current_batch": S.current_batch()})


@accounting_bp.route('/api/tasks', methods=['POST'])
def api_task_create():
    """新建核算批次：这是批次号唯一的产生入口。"""
    data = request.get_json(silent=True) or {}
    case_name = (data.get('case_name') or '').strip()
    period = (data.get('period') or '').strip()
    org_id = data.get('org_id')
    if not case_name or not period:
        return jsonify({'success': False, 'error': '案例名称与核算周期必填'}), 400
    org = M.fetch_one("organizations", "WHERE id=?", (org_id,)) if org_id else None
    day = datetime.now().strftime('%Y%m%d')
    rows = M.fetch_all("accounting_batches", "WHERE batch_no LIKE ?", ("B%s-%%" % day,))
    batch_no = "B%s-%03d" % (day, len(rows) + 1)
    while M.fetch_one("accounting_batches", "WHERE batch_no=?", (batch_no,)):
        batch_no = "B%s-%03d" % (day, len(rows) + 2)
    M.execute('''INSERT INTO accounting_batches
        (batch_no, case_name, period, org_id, org_name, raw_layer, std_layer,
         theme_layer, app_layer, status)
        VALUES (?,?,?,?,?,?,?,?,?,?)''',
        (batch_no, case_name, period, org_id if org else None,
         org["org_name"] if org else "", "原始层：待采集填报记录", "标准层：待汇聚",
         "主题层：待执行核算", "应用层：待生成结果", "进行中"))
    M.execute('''INSERT INTO system_configs (config_key, config_value, description)
        VALUES ('current_batch', ?, '当前核算批次')
        ON CONFLICT(config_key) DO UPDATE SET config_value=excluded.config_value''',
        (batch_no,))
    return jsonify({'success': True, 'batch_no': batch_no})


@accounting_bp.route('/api/tasks/<batch_no>/activate', methods=['POST'])
def api_task_activate(batch_no):
    if not M.fetch_one("accounting_batches", "WHERE batch_no=?", (batch_no,)):
        return jsonify({'success': False, 'error': '批次不存在'}), 404
    M.execute('''INSERT INTO system_configs (config_key, config_value, description)
        VALUES ('current_batch', ?, '当前核算批次')
        ON CONFLICT(config_key) DO UPDATE SET config_value=excluded.config_value''',
        (batch_no,))
    return jsonify({'success': True, 'current_batch': batch_no})


@accounting_bp.route('/api/tasks/<batch_no>/archive', methods=['POST'])
def api_task_archive(batch_no):
    M.execute("UPDATE accounting_batches SET status='已归档' WHERE batch_no=?", (batch_no,))
    return jsonify({'success': True, 'batch_no': batch_no})


@accounting_bp.route('/api/run', methods=['POST'])
def api_run():
    """执行核算：采集该批次填报 → 规则分发 → 闭合校验 → 留痕 → 更新状态。"""
    data = request.get_json(silent=True) or {}
    bn = S.resolve_batch(data.get('batch_no'))
    result = S.execute_run(bn)
    return jsonify({'success': True, 'result': {k: v for k, v in result.items()
                                                if k in ('batch_no', 'records', 'details')},
                    'closure': result['closure']})


@accounting_bp.route('')
@accounting_bp.route('/')
def console():
    if not session.get('user_id'):
        return redirect(url_for('auth.login_page'))
    view = request.args.get('view', 'records')
    if view not in VIEWS:
        view = 'records'
    ctx = _ctx()
    return render_template('accounting.html', view=view, views=VIEWS,
                           title=VIEWS[view], **ctx)


@accounting_bp.route('/api/meta')
def api_meta():
    ctx = _ctx()
    return jsonify({"batches": ctx["batches"], "orgs": ctx["orgs"],
                    "batch_no": ctx["batch_no"], "selected_org": ctx["selected_org"],
                    "current_batch": ctx["current_batch"]})


@accounting_bp.route('/api/linkage')
def api_linkage():
    ctx = _ctx()
    return jsonify({"linkage": S.linkage(request.args.get('org_id'), ctx["batch_no"]),
                    "closure": ctx["closure"]})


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
    return jsonify(S.recompute())


@accounting_bp.route('/api/allocation')
def api_allocation():
    return jsonify(S.allocate(_ctx()["batch_no"]))


@accounting_bp.route('/api/mrv')
def api_mrv():
    return jsonify(_ctx()["steps"])


@accounting_bp.route('/api/factor_match')
def api_factor_match():
    return jsonify(S.factor_match_demo())
