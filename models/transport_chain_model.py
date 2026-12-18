# models/transport_chain_model.py
import sqlite3
import json
from models.database import get_db

DEFAULT_BATCH_NO = 'B20241217-003'


def _current_batch_or_default():
    with get_db() as conn:
        r = conn.execute("SELECT config_value FROM system_configs "
                         "WHERE config_key='current_batch'").fetchone()
        return r[0] if r and r[0] else DEFAULT_BATCH_NO

# 列表查询与单条查询的共同字段（含填报归属组织与核算批次）
LIST_FIELDS = '''id, chain_type, start_location, end_location,
       train_type, seat_type, energy_type, transport_mode,
       distance, weight, turnover,
       rail_emission, rail_intensity, rail_energy_intensity,
       road_emission, road_intensity,
       reduction_amount, reduction_rate,
       chain_transport, chain_handling, chain_storage, chain_other,
       org_id, org_name, batch_no, activity_items, segments, created_at'''


class TransportChainDAO:
    """运输链数据访问对象"""

    @staticmethod
    def get_all(org_id=None, batch_no=None):
        """获取运输链记录，可按填报归属组织与核算批次筛选。"""
        where, args = [], []
        if org_id not in (None, '', 'all'):
            where.append('org_id = ?')
            args.append(org_id)
        if batch_no not in (None, '', 'all'):
            where.append('batch_no = ?')
            args.append(batch_no)
        sql = 'SELECT %s FROM transport_chain_records' % LIST_FIELDS
        if where:
            sql += ' WHERE ' + ' AND '.join(where)
        sql += ' ORDER BY created_at DESC, id DESC'
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, args)
            return [dict(row) for row in cursor.fetchall()]

    @staticmethod
    def get_by_id(record_id):
        """根据ID获取记录"""
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT %s, route_data
                FROM transport_chain_records
                WHERE id = ?
            ''' % LIST_FIELDS, (record_id,))  # LIST_FIELDS 已含 activity_items
            row = cursor.fetchone()
            return dict(row) if row else None

    @staticmethod
    def create(data):
        """创建新记录"""
        with get_db() as conn:
            cursor = conn.cursor()

            # 检查表是否存在，不存在则创建
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS transport_chain_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chain_type TEXT,
                    start_location TEXT,
                    end_location TEXT,
                    train_type TEXT,
                    seat_type TEXT,
                    energy_type TEXT,
                    transport_mode TEXT,
                    distance REAL,
                    weight REAL,
                    turnover REAL,
                    rail_emission REAL,
                    rail_intensity REAL,
                    rail_energy_intensity REAL,
                    road_emission REAL,
                    road_intensity REAL,
                    road_energy_intensity REAL,
                    reduction_amount REAL,
                    reduction_rate REAL,
                    chain_transport REAL,
                    chain_handling REAL,
                    chain_storage REAL,
                    chain_other REAL,
                    route_data TEXT,
                    org_id INTEGER,
                    org_name TEXT,
                    batch_no TEXT,
                    activity_items TEXT,
                    segments TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            cursor.execute("PRAGMA table_info(transport_chain_records)")
            cols = {r[1] for r in cursor.fetchall()}
            for col, decl in (("org_id", "INTEGER"), ("org_name", "TEXT"),
                             ("batch_no", "TEXT"), ("activity_items", "TEXT"),
                             ("segments", "TEXT")):
                if col not in cols:
                    cursor.execute("ALTER TABLE transport_chain_records ADD COLUMN %s %s" % (col, decl))

            cursor.execute('''
                INSERT INTO transport_chain_records
                (chain_type, start_location, end_location, train_type, seat_type,
                 energy_type, transport_mode, distance, weight, turnover,
                 rail_emission, rail_intensity, rail_energy_intensity,
                 road_emission, road_intensity, road_energy_intensity,
                 reduction_amount, reduction_rate,
                 chain_transport, chain_handling, chain_storage, chain_other,
                 route_data, org_id, org_name, batch_no, activity_items, segments)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                data.get('chain_type', '客运'),
                data.get('start_location', ''),
                data.get('end_location', ''),
                data.get('train_type', ''),
                data.get('seat_type', ''),
                data.get('energy_type', ''),
                data.get('transport_mode', ''),
                data.get('distance', 0),
                data.get('weight', 0),
                data.get('turnover', 0),
                data.get('rail_emission', 0),
                data.get('rail_intensity', 0),
                data.get('rail_energy_intensity', 0),
                data.get('road_emission', 0),
                data.get('road_intensity', 0),
                data.get('road_energy_intensity', 0),
                data.get('reduction_amount', 0),
                data.get('reduction_rate', 0),
                data.get('chain_transport', 0),
                data.get('chain_handling', 0),
                data.get('chain_storage', 0),
                data.get('chain_other', 0),
                json.dumps(data.get('route_data', [])),
                data.get('org_id'),
                data.get('org_name', ''),
                data.get('batch_no') or _current_batch_or_default(),
                json.dumps(data.get('activity_items', []), ensure_ascii=False),
                json.dumps(data.get('segments', []), ensure_ascii=False),
            ))
            conn.commit()
            return cursor.lastrowid

    @staticmethod
    def update(record_id, data):
        """更新记录"""
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE transport_chain_records
                SET chain_type = ?, start_location = ?, end_location = ?,
                    train_type = ?, seat_type = ?, energy_type = ?, transport_mode = ?,
                    distance = ?, weight = ?, turnover = ?,
                    rail_emission = ?, rail_intensity = ?, rail_energy_intensity = ?,
                    road_emission = ?, road_intensity = ?, road_energy_intensity = ?,
                    reduction_amount = ?, reduction_rate = ?,
                    chain_transport = ?, chain_handling = ?, chain_storage = ?, chain_other = ?,
                    route_data = ?, org_id = ?, org_name = ?, batch_no = ?,
                    activity_items = ?, segments = ?
                WHERE id = ?
            ''', (
                data.get('chain_type', '客运'),
                data.get('start_location', ''),
                data.get('end_location', ''),
                data.get('train_type', ''),
                data.get('seat_type', ''),
                data.get('energy_type', ''),
                data.get('transport_mode', ''),
                data.get('distance', 0),
                data.get('weight', 0),
                data.get('turnover', 0),
                data.get('rail_emission', 0),
                data.get('rail_intensity', 0),
                data.get('rail_energy_intensity', 0),
                data.get('road_emission', 0),
                data.get('road_intensity', 0),
                data.get('road_energy_intensity', 0),
                data.get('reduction_amount', 0),
                data.get('reduction_rate', 0),
                data.get('chain_transport', 0),
                data.get('chain_handling', 0),
                data.get('chain_storage', 0),
                data.get('chain_other', 0),
                json.dumps(data.get('route_data', [])),
                data.get('org_id'),
                data.get('org_name', ''),
                data.get('batch_no') or _current_batch_or_default(),
                json.dumps(data.get('activity_items', []), ensure_ascii=False),
                json.dumps(data.get('segments', []), ensure_ascii=False),
                record_id
            ))
            conn.commit()
            return cursor.rowcount > 0

    @staticmethod
    def delete(record_id):
        """删除记录"""
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('DELETE FROM transport_chain_records WHERE id = ?', (record_id,))
            conn.commit()
            return cursor.rowcount > 0

    @staticmethod
    def delete_batch(ids):
        """批量删除"""
        if not ids:
            return 0
        with get_db() as conn:
            cursor = conn.cursor()
            placeholders = ','.join('?' * len(ids))
            cursor.execute(f'DELETE FROM transport_chain_records WHERE id IN ({placeholders})', ids)
            conn.commit()
            return cursor.rowcount
