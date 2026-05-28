import sqlite3
import json
import os
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime, date

DB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pet_shelter.db')

VALID_PET_TYPES = {'狗', '猫', '兔子', '鸟', '其他'}
VALID_MENTAL_STATUSES = {'正常', '偏差', '较差'}


def init_db():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS pets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            type TEXT NOT NULL,
            owner_name TEXT NOT NULL,
            owner_phone TEXT NOT NULL,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pet_id INTEGER NOT NULL,
            check_in_date TEXT NOT NULL,
            check_out_date TEXT NOT NULL,
            daily_fee INTEGER NOT NULL,
            status TEXT DEFAULT 'active',
            total_fee INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (pet_id) REFERENCES pets(id)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS daily_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_id INTEGER NOT NULL,
            record_date TEXT NOT NULL,
            diet_status TEXT,
            mental_status TEXT NOT NULL,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (booking_id) REFERENCES bookings(id)
        )
    ''')
    conn.commit()
    conn.close()


def dict_factory(cursor, row):
    d = {}
    for idx, col in enumerate(cursor.description):
        d[col[0]] = row[idx]
    return d


def get_db_connection():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = dict_factory
    return conn


def check_date_conflict(pet_id, check_in_date, check_out_date, exclude_booking_id=None):
    conn = get_db_connection()
    cursor = conn.cursor()
    query = '''
        SELECT * FROM bookings
        WHERE pet_id = ? AND status != 'cancelled'
        AND ? < check_out_date AND ? > check_in_date
    '''
    params = [pet_id, check_in_date, check_out_date]
    if exclude_booking_id:
        query += ' AND id != ?'
        params.append(exclude_booking_id)
    cursor.execute(query, params)
    conflicts = cursor.fetchall()
    conn.close()
    return len(conflicts) > 0


def calculate_days(check_in_date, check_out_date):
    d1 = datetime.strptime(check_in_date, '%Y-%m-%d').date()
    d2 = datetime.strptime(check_out_date, '%Y-%m-%d').date()
    return (d2 - d1).days


class RequestHandler(BaseHTTPRequestHandler):
    def _set_headers(self, status_code=200, content_type='application/json'):
        self.send_response(status_code)
        self.send_header('Content-Type', content_type)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def do_OPTIONS(self):
        self._set_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path == '/' or path == '/index.html':
            self._serve_static('index.html')
            return

        if path == '/api/pets':
            self._get_pets()
        elif path == '/api/bookings':
            self._get_bookings()
        elif path == '/api/daily-records':
            self._get_daily_records()
        elif path == '/api/monthly-income':
            self._get_monthly_income()
        else:
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': 'Not Found'}).encode())

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length).decode()
        data = json.loads(body) if body else {}

        if path == '/api/pets':
            self._create_pet(data)
        elif path == '/api/bookings':
            self._create_booking(data)
        elif path == '/api/daily-records':
            self._create_daily_record(data)
        elif path == '/api/bookings/settle':
            self._settle_booking(data)
        else:
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': 'Not Found'}).encode())

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        parts = path.strip('/').split('/')

        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length).decode()
        data = json.loads(body) if body else {}

        if len(parts) == 3 and parts[0] == 'api' and parts[1] == 'pets':
            self._update_pet(int(parts[2]), data)
        elif len(parts) == 3 and parts[0] == 'api' and parts[1] == 'bookings':
            self._update_booking(int(parts[2]), data)
        elif len(parts) == 3 and parts[0] == 'api' and parts[1] == 'daily-records':
            self._update_daily_record(int(parts[2]), data)
        else:
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': 'Not Found'}).encode())

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        parts = path.strip('/').split('/')

        if len(parts) == 3 and parts[0] == 'api' and parts[1] == 'pets':
            self._delete_pet(int(parts[2]))
        elif len(parts) == 3 and parts[0] == 'api' and parts[1] == 'bookings':
            self._delete_booking(int(parts[2]))
        elif len(parts) == 3 and parts[0] == 'api' and parts[1] == 'daily-records':
            self._delete_daily_record(int(parts[2]))
        else:
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': 'Not Found'}).encode())

    def _serve_static(self, filename):
        filepath = os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)
        if os.path.exists(filepath):
            self._set_headers(200, 'text/html; charset=utf-8')
            with open(filepath, 'r', encoding='utf-8') as f:
                self.wfile.write(f.read().encode())
        else:
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': 'Not Found'}).encode())

    def _get_pets(self):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM pets ORDER BY created_at DESC')
        pets = cursor.fetchall()
        conn.close()
        self._set_headers(200)
        self.wfile.write(json.dumps(pets, ensure_ascii=False).encode())

    def _create_pet(self, data):
        required = ['name', 'type', 'owner_name', 'owner_phone']
        if not all(k in data for k in required):
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '缺少必要字段'}).encode())
            return
        if data['type'] not in VALID_PET_TYPES:
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '无效的宠物类型，可选值：狗、猫、兔子、鸟、其他'}).encode())
            return
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO pets (name, type, owner_name, owner_phone, notes)
            VALUES (?, ?, ?, ?, ?)
        ''', (data['name'], data['type'], data['owner_name'], data['owner_phone'], data.get('notes', '')))
        conn.commit()
        pet_id = cursor.lastrowid
        cursor.execute('SELECT * FROM pets WHERE id = ?', (pet_id,))
        pet = cursor.fetchone()
        conn.close()
        self._set_headers(201)
        self.wfile.write(json.dumps(pet, ensure_ascii=False).encode())

    def _update_pet(self, pet_id, data):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM pets WHERE id = ?', (pet_id,))
        pet = cursor.fetchone()
        if not pet:
            conn.close()
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': '宠物不存在'}).encode())
            return
        pet_type = data.get('type', pet['type'])
        if pet_type not in VALID_PET_TYPES:
            conn.close()
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '无效的宠物类型，可选值：狗、猫、兔子、鸟、其他'}).encode())
            return
        cursor.execute('''
            UPDATE pets SET name = ?, type = ?, owner_name = ?, owner_phone = ?, notes = ?
            WHERE id = ?
        ''', (data.get('name'), pet_type, data.get('owner_name'),
              data.get('owner_phone'), data.get('notes', ''), pet_id))
        conn.commit()
        cursor.execute('SELECT * FROM pets WHERE id = ?', (pet_id,))
        pet = cursor.fetchone()
        conn.close()
        self._set_headers(200)
        self.wfile.write(json.dumps(pet, ensure_ascii=False).encode())

    def _delete_pet(self, pet_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM pets WHERE id = ?', (pet_id,))
        if not cursor.fetchone():
            conn.close()
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': '宠物不存在'}).encode())
            return
        cursor.execute('DELETE FROM daily_records WHERE booking_id IN (SELECT id FROM bookings WHERE pet_id = ?)', (pet_id,))
        cursor.execute('DELETE FROM bookings WHERE pet_id = ?', (pet_id,))
        cursor.execute('DELETE FROM pets WHERE id = ?', (pet_id,))
        conn.commit()
        conn.close()
        self._set_headers(200)
        self.wfile.write(json.dumps({'message': '删除成功'}).encode())

    def _get_bookings(self):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT b.*, p.name as pet_name, p.type as pet_type,
                   p.owner_name, p.owner_phone
            FROM bookings b
            JOIN pets p ON b.pet_id = p.id
            ORDER BY b.check_in_date DESC
        ''')
        bookings = cursor.fetchall()
        conn.close()
        self._set_headers(200)
        self.wfile.write(json.dumps(bookings, ensure_ascii=False).encode())

    def _create_booking(self, data):
        required = ['pet_id', 'check_in_date', 'check_out_date', 'daily_fee']
        if not all(k in data for k in required):
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '缺少必要字段'}).encode())
            return
        if check_date_conflict(data['pet_id'], data['check_in_date'], data['check_out_date']):
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '该宠物在此时间段已有预约'}).encode())
            return
        days = calculate_days(data['check_in_date'], data['check_out_date'])
        if days <= 0:
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '离开日期必须晚于入住日期'}).encode())
            return
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO bookings (pet_id, check_in_date, check_out_date, daily_fee, total_fee)
            VALUES (?, ?, ?, ?, ?)
        ''', (data['pet_id'], data['check_in_date'], data['check_out_date'],
              data['daily_fee'], days * data['daily_fee']))
        conn.commit()
        booking_id = cursor.lastrowid
        cursor.execute('''
            SELECT b.*, p.name as pet_name, p.type as pet_type,
                   p.owner_name, p.owner_phone
            FROM bookings b
            JOIN pets p ON b.pet_id = p.id
            WHERE b.id = ?
        ''', (booking_id,))
        booking = cursor.fetchone()
        conn.close()
        self._set_headers(201)
        self.wfile.write(json.dumps(booking, ensure_ascii=False).encode())

    def _update_booking(self, booking_id, data):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM bookings WHERE id = ?', (booking_id,))
        existing = cursor.fetchone()
        if not existing:
            conn.close()
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': '预约不存在'}).encode())
            return
        pet_id = data.get('pet_id', existing['pet_id'])
        check_in_date = data.get('check_in_date', existing['check_in_date'])
        check_out_date = data.get('check_out_date', existing['check_out_date'])
        daily_fee = data.get('daily_fee', existing['daily_fee'])
        if check_date_conflict(pet_id, check_in_date, check_out_date, booking_id):
            conn.close()
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '该宠物在此时间段已有预约'}).encode())
            return
        days = calculate_days(check_in_date, check_out_date)
        if days <= 0:
            conn.close()
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '离开日期必须晚于入住日期'}).encode())
            return
        total_fee = days * daily_fee
        cursor.execute('''
            UPDATE bookings SET pet_id = ?, check_in_date = ?, check_out_date = ?,
                                daily_fee = ?, total_fee = ?, status = ?
            WHERE id = ?
        ''', (pet_id, check_in_date, check_out_date, daily_fee, total_fee,
              data.get('status', existing['status']), booking_id))
        conn.commit()
        cursor.execute('''
            SELECT b.*, p.name as pet_name, p.type as pet_type,
                   p.owner_name, p.owner_phone
            FROM bookings b
            JOIN pets p ON b.pet_id = p.id
            WHERE b.id = ?
        ''', (booking_id,))
        booking = cursor.fetchone()
        conn.close()
        self._set_headers(200)
        self.wfile.write(json.dumps(booking, ensure_ascii=False).encode())

    def _delete_booking(self, booking_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM bookings WHERE id = ?', (booking_id,))
        if not cursor.fetchone():
            conn.close()
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': '预约不存在'}).encode())
            return
        cursor.execute('DELETE FROM daily_records WHERE booking_id = ?', (booking_id,))
        cursor.execute('DELETE FROM bookings WHERE id = ?', (booking_id,))
        conn.commit()
        conn.close()
        self._set_headers(200)
        self.wfile.write(json.dumps({'message': '删除成功'}).encode())

    def _settle_booking(self, data):
        if 'booking_id' not in data:
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '缺少booking_id'}).encode())
            return
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM bookings WHERE id = ?', (data['booking_id'],))
        booking = cursor.fetchone()
        if not booking:
            conn.close()
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': '预约不存在'}).encode())
            return
        days = calculate_days(booking['check_in_date'], booking['check_out_date'])
        total_fee = days * booking['daily_fee']
        cursor.execute('''
            UPDATE bookings SET status = 'completed', total_fee = ?
            WHERE id = ?
        ''', (total_fee, data['booking_id']))
        conn.commit()
        cursor.execute('''
            SELECT b.*, p.name as pet_name, p.type as pet_type,
                   p.owner_name, p.owner_phone
            FROM bookings b
            JOIN pets p ON b.pet_id = p.id
            WHERE b.id = ?
        ''', (data['booking_id'],))
        booking = cursor.fetchone()
        conn.close()
        self._set_headers(200)
        self.wfile.write(json.dumps({
            'booking': booking,
            'days': days,
            'total_fee': total_fee,
            'total_fee_yuan': total_fee / 100
        }, ensure_ascii=False).encode())

    def _get_daily_records(self):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT dr.*, b.pet_id, p.name as pet_name,
                   b.check_in_date, b.check_out_date
            FROM daily_records dr
            JOIN bookings b ON dr.booking_id = b.id
            JOIN pets p ON b.pet_id = p.id
            ORDER BY dr.record_date DESC, dr.created_at DESC
        ''')
        records = cursor.fetchall()
        conn.close()
        self._set_headers(200)
        self.wfile.write(json.dumps(records, ensure_ascii=False).encode())

    def _create_daily_record(self, data):
        required = ['booking_id', 'record_date', 'mental_status']
        if not all(k in data for k in required):
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '缺少必要字段'}).encode())
            return
        if data['mental_status'] not in VALID_MENTAL_STATUSES:
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '无效的精神状态，可选值：正常、偏差、较差'}).encode())
            return
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM bookings WHERE id = ?', (data['booking_id'],))
        if not cursor.fetchone():
            conn.close()
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': '预约不存在'}).encode())
            return
        cursor.execute('''
            INSERT INTO daily_records (booking_id, record_date, diet_status, mental_status, notes)
            VALUES (?, ?, ?, ?, ?)
        ''', (data['booking_id'], data['record_date'], data.get('diet_status', ''),
              data['mental_status'], data.get('notes', '')))
        conn.commit()
        record_id = cursor.lastrowid
        cursor.execute('''
            SELECT dr.*, b.pet_id, p.name as pet_name,
                   b.check_in_date, b.check_out_date
            FROM daily_records dr
            JOIN bookings b ON dr.booking_id = b.id
            JOIN pets p ON b.pet_id = p.id
            WHERE dr.id = ?
        ''', (record_id,))
        record = cursor.fetchone()
        conn.close()
        self._set_headers(201)
        self.wfile.write(json.dumps(record, ensure_ascii=False).encode())

    def _update_daily_record(self, record_id, data):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM daily_records WHERE id = ?', (record_id,))
        record = cursor.fetchone()
        if not record:
            conn.close()
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': '记录不存在'}).encode())
            return
        mental_status = data.get('mental_status', record['mental_status'])
        if mental_status not in VALID_MENTAL_STATUSES:
            conn.close()
            self._set_headers(400)
            self.wfile.write(json.dumps({'error': '无效的精神状态，可选值：正常、偏差、较差'}).encode())
            return
        cursor.execute('''
            UPDATE daily_records SET record_date = ?, diet_status = ?, mental_status = ?, notes = ?
            WHERE id = ?
        ''', (data.get('record_date'), data.get('diet_status', ''),
              mental_status, data.get('notes', ''), record_id))
        conn.commit()
        cursor.execute('''
            SELECT dr.*, b.pet_id, p.name as pet_name,
                   b.check_in_date, b.check_out_date
            FROM daily_records dr
            JOIN bookings b ON dr.booking_id = b.id
            JOIN pets p ON b.pet_id = p.id
            WHERE dr.id = ?
        ''', (record_id,))
        record = cursor.fetchone()
        conn.close()
        self._set_headers(200)
        self.wfile.write(json.dumps(record, ensure_ascii=False).encode())

    def _delete_daily_record(self, record_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM daily_records WHERE id = ?', (record_id,))
        if not cursor.fetchone():
            conn.close()
            self._set_headers(404)
            self.wfile.write(json.dumps({'error': '记录不存在'}).encode())
            return
        cursor.execute('DELETE FROM daily_records WHERE id = ?', (record_id,))
        conn.commit()
        conn.close()
        self._set_headers(200)
        self.wfile.write(json.dumps({'message': '删除成功'}).encode())

    def _get_monthly_income(self):
        today = date.today()
        year = today.year
        month = today.month
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT SUM(total_fee) as total_income, COUNT(*) as completed_bookings
            FROM bookings
            WHERE status = 'completed'
            AND strftime('%Y', check_out_date) = ?
            AND strftime('%m', check_out_date) = ?
        ''', (str(year), f'{month:02d}'))
        result = cursor.fetchone()
        cursor.execute('''
            SELECT b.*, p.name as pet_name, p.owner_name
            FROM bookings b
            JOIN pets p ON b.pet_id = p.id
            WHERE b.status = 'completed'
            AND strftime('%Y', b.check_out_date) = ?
            AND strftime('%m', b.check_out_date) = ?
            ORDER BY b.check_out_date DESC
        ''', (str(year), f'{month:02d}'))
        bookings = cursor.fetchall()
        conn.close()
        total = result['total_income'] or 0
        self._set_headers(200)
        self.wfile.write(json.dumps({
            'year': year,
            'month': month,
            'total_income': total,
            'total_income_yuan': total / 100,
            'completed_bookings': result['completed_bookings'] or 0,
            'bookings': bookings
        }, ensure_ascii=False).encode())

    def log_message(self, format, *args):
        pass


def main():
    init_db()
    server_address = ('localhost', 5050)
    httpd = HTTPServer(server_address, RequestHandler)
    print('宠物寄养管理系统已启动')
    print('访问地址: http://localhost:5050')
    print('按 Ctrl+C 停止服务')
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print('\n服务已停止')
        httpd.server_close()


if __name__ == '__main__':
    main()
