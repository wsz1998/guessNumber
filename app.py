from odds import rate, winning_tags, points
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import ssl
import threading
import time
from contextlib import contextmanager
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from pathlib import Path

DB = '/var/lib/pc28-room/room.sqlite'
lock = threading.RLock()
PERIOD = 40
ADMIN = "wsz1998"

@contextmanager
def transaction():
    with lock:
        db = sqlite3.connect(DB)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

def initialize():
    with transaction() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT UNIQUE,salt BLOB,hash BLOB,avatar TEXT,balance INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,uid INTEGER,expires INTEGER);
        CREATE TABLE IF NOT EXISTS rounds(id INTEGER PRIMARY KEY,start INTEGER,closed INTEGER DEFAULT 0,result TEXT);
        CREATE TABLE IF NOT EXISTS bets(id INTEGER PRIMARY KEY,rid INTEGER,uid INTEGER,tag TEXT,amount INTEGER,hit INTEGER);
        CREATE INDEX IF NOT EXISTS by_round ON bets(rid,uid);
        CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY,uid INTEGER,rid INTEGER,delta INTEGER,balance INTEGER,stamp REAL);
        CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,uid INTEGER,body TEXT,stamp REAL);
        CREATE TABLE IF NOT EXISTS pending(id INTEGER PRIMARY KEY,body TEXT,due REAL);
        CREATE TABLE IF NOT EXISTS attempts(ip TEXT PRIMARY KEY,started REAL,count INTEGER);
        """)
        if not db.execute('SELECT 1 FROM rounds LIMIT 1').fetchone():
            db.execute('INSERT INTO rounds(start) VALUES(?)',(int(time.time()),))

        db.execute('BEGIN IMMEDIATE') if not db.in_transaction else None
        if 'rate10' not in [c[1] for c in db.execute('PRAGMA table_info(bets)')]:
            db.execute('ALTER TABLE bets ADD COLUMN rate10 INTEGER')
            db.execute('ALTER TABLE bets ADD COLUMN paid10 INTEGER')
            db.execute('CREATE TABLE pricing(first_round INTEGER)')
            db.execute('INSERT INTO pricing SELECT MAX(id)+1 FROM rounds')
            db.execute('UPDATE users SET balance=balance*10')
            db.execute('UPDATE ledger SET delta=delta*10,balance=balance*10')

        db.execute('CREATE TABLE IF NOT EXISTS draw_control(id INTEGER PRIMARY KEY, paused_at REAL)')
        if not db.execute('SELECT 1 FROM draw_control').fetchone():
            db.execute('INSERT INTO draw_control VALUES(1,NULL)')
            # Keep the elapsed fraction of the current period across the schedule change.
            now=time.time()
            db.execute('UPDATE rounds SET start=?-MIN(40,MAX(0,(?-start)*40.0/180)) WHERE result IS NULL',(now,now))

def paused_at(db):
    return db.execute('SELECT paused_at FROM draw_control WHERE id=1').fetchone()[0]

def announce(db,body,uid=None):
    db.execute('INSERT INTO messages(uid,body,stamp) VALUES(?,?,?)',(uid,body,time.time()))

def advance(db):
    now=time.time()
    paused=paused_at(db)
    while True:
        r=db.execute('SELECT * FROM rounds ORDER BY id DESC LIMIT 1').fetchone()
        rid=r['id']
        if paused is not None:
            break
        if now>=r['start']+30 and not r['closed']:
            lines=[]
            for u in db.execute('SELECT * FROM users'):
                bets=list(db.execute('SELECT tag,amount FROM bets WHERE uid=? AND rid=?',(u['id'],rid)))
                detail='、'.join(b['tag']+' × '+str(b['amount']) for b in bets) or '未下注'
                lines.append('{}：{}，共 {}，余额 {}'.format(u['name'],detail,sum(b['amount'] for b in bets),points(u['balance'])))
            announce(db,'第 {} 期封盘\n'.format(rid)+'\n'.join(lines))
            db.execute('UPDATE rounds SET closed=1 WHERE id=?',(rid,))
        if now<r['start']+PERIOD:
            break
        nums=[secrets.randbelow(10) for _ in range(3)]
        value=sum(nums)
        size='小' if value<=13 else '大'
        odd='单' if value%2 else '双'
        tags=winning_tags(nums)
        winners=[]
        bets=db.execute('SELECT bets.*,users.name FROM bets JOIN users ON users.id=bets.uid WHERE rid=? AND hit IS NULL',(rid,)).fetchall()
        for bet in bets:
            hit=bet['tag'] in tags
            mult=bet['rate10']
            paid=(bet['amount']*mult if hit else 0) if mult is not None else None
            db.execute('UPDATE bets SET hit=?,paid10=? WHERE id=?',(hit,paid,bet['id']))
            if paid:
                uid=bet['uid']
                db.execute('UPDATE users SET balance=balance+? WHERE id=?',(paid,uid))
                db.execute('INSERT INTO ledger(uid,rid,delta,balance,stamp) SELECT id,?,?,balance,? FROM users WHERE id=?',(rid,paid,now,uid))
            if hit:
                winners.append('{} {} {}'.format(bet['name'],bet['tag'],'返还 '+points(paid)+' 积分' if paid else '旧注待结算'))
        result=' + '.join(map(str,nums))+' = '+str(value)+'（'+size+odd+'）'
        db.execute('UPDATE rounds SET result=? WHERE id=?',(result,rid))
        announce(db,'第 {} 期开奖：{}\n{}'.format(rid,result,'、'.join(winners) or '无人命中'))
        db.execute('INSERT INTO rounds(start) VALUES(?)',(r['start']+PERIOD,))
    for p in db.execute('SELECT * FROM pending WHERE due<=? ORDER BY id',(now,)).fetchall():
        announce(db,p['body'])
        db.execute('DELETE FROM pending WHERE id=?',(p['id'],))
    return rid,r['start']

rule=re.compile(r'(?:数字([0-9]+)\s+|(极大|极小|豹子|顺子|对子|大单|大双|小单|小双|单|双|大|小)\s*)([0-9]+)')
def handle_message(db,u,t):
    rid,start=advance(db)
    uid=u['id']
    balance=db.execute('SELECT balance FROM users WHERE id=?',(uid,)).fetchone()[0]
    announce(db,t,uid)
    paused=paused_at(db)
    if t in ('关闭开奖','开启开奖'):
        if u['name']!=ADMIN:
            return '仅管理员可控制开奖'
        if t=='关闭开奖':
            if paused is not None:
                return '开奖已暂停'
            db.execute('UPDATE draw_control SET paused_at=?',(time.time(),))
            announce(db,'管理员已暂停开奖和下注，本期已受理的下注保留。')
        else:
            if paused is None:
                return '开奖已开启'
            db.execute('UPDATE rounds SET start=start+? WHERE id=?',(time.time()-paused,rid))
            db.execute('UPDATE draw_control SET paused_at=NULL')
            announce(db,'管理员已恢复开奖，本期继续倒计时。')
        return
    if t.startswith('查分'):
        return '当前积分 '+points(balance)
    if re.match(r'^(?:[大小单双]|数字|极大|极小|豹子|顺子|对子)\s*(?:[单双]?\s*[0-9+\-]|$)|^[0-9]+\s*押',t):
        if paused is not None:
            return '开奖已暂停，本条下注未受理'
        if time.time()>=start+30 or db.execute('SELECT closed FROM rounds WHERE id=?',(rid,)).fetchone()[0]:
            return '已封盘，本条下注未受理'
        bets=[]
        while t:
            direct=re.match(r'([0-9]+)\s*押\s*([0-9]+)',t)
            m=direct or rule.match(t)
            if not m:
                return '格式有误，整条下注未受理'
            number=m[2] if direct else m[1]
            if number and int(number)>27:
                return '点数范围 0–27，整条下注未受理'
            tag='数字'+str(int(number)) if number else m[2]
            amount=int(m[1] if direct else m[3])
            cap=60000 if tag in ('单','双','大','小') else 30000 if tag in ('小单','大单','小双','大双') else 10000
            if not 10<=amount<=cap:
                return '{} 每注限 10–{} 积分，整条下注未受理'.format(tag,cap)
            bets.append((rid,uid,tag,amount))
            t=t[m.end():]
            if t:
                sep=re.match(r'(?:\s*[,，]\s*|\s+)(?=\S)',t)
                if not sep:
                    return '格式有误，整条下注未受理'
                t=t[sep.end():]
        delta=-sum(b[3] for b in bets)
        rows=[b+(rate(b[2]),) for b in bets]
        exposure=sum(b[0]*b[1] for b in db.execute('SELECT amount,rate10 FROM bets WHERE rid=? AND uid=? AND rate10 IS NOT NULL',(rid,uid)))
        if balance+exposure+sum(b[3]*(b[4] or 0) for b in rows)>2**62:
            return '本期可返还积分超过账户上限，请减少下注'
        db.executemany('INSERT INTO bets(rid,uid,tag,amount,rate10) VALUES(?,?,?,?,?)',rows)
        reply='第 {} 期下注成功，共 {} 积分'.format(rid,-delta)
    else:
        return
    delta*=10
    balance+=delta
    db.execute('UPDATE users SET balance=? WHERE id=?',(balance,uid))
    db.execute('INSERT INTO ledger(uid,rid,delta,balance,stamp) VALUES(?,?,?,?,?)',(uid,rid,delta,balance,time.time()))
    return reply+'，余额 '+points(balance)

def digest(p,salt):
    return hashlib.pbkdf2_hmac('sha256',p.encode(),salt,240000)

class Handler(BaseHTTPRequestHandler):
    def send_data(self,status,obj,cookie=None,html=False):
        data=obj if html else json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type','text/html; charset=utf-8' if html else 'application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(data)))
        if cookie is not None:
            self.send_header('Set-Cookie','session='+cookie+'; HttpOnly; Secure; SameSite=Strict; Path=/')
        self.end_headers()
        self.wfile.write(data)

    def token(self):
        c=SimpleCookie()
        c.load(self.headers.get('Cookie',''))
        raw=c['session'].value if 'session' in c else ''
        return hashlib.sha256(raw.encode()).hexdigest()

    def user(self,db):
        return db.execute('SELECT users.* FROM sessions JOIN users ON users.id=uid WHERE token=? AND expires>?',(self.token(),time.time())).fetchone()

    def do_GET(self):
        if self.path=='/':
            return self.send_data(200,Path('/opt/pc28-room/index.html').read_bytes(),html=True)
        if self.path!='/api/state':
            return self.send_data(404,{})
        with transaction() as db:
            u=self.user(db)
            if not u:
                return self.send_data(401,{})
            rid,start=advance(db)
            messages=db.execute("""SELECT m.id,body,stamp,name,avatar FROM messages m LEFT JOIN users ON users.id=m.uid ORDER BY m.id DESC LIMIT 200""").fetchall()
            draws=db.execute('SELECT id,result FROM rounds WHERE result IS NOT NULL ORDER BY id DESC LIMIT 20')
            bets=db.execute('SELECT rid,tag,amount,hit,rate10,paid10 FROM bets WHERE uid=? ORDER BY id DESC LIMIT 50',(u['id'],))
            stake=db.execute('SELECT coalesce(sum(amount),0) FROM bets WHERE uid=? AND rid=?',(u['id'],rid)).fetchone()[0]
            ranking=[dict(name=row['name'],balance=points(row['balance'])) for row in db.execute('SELECT name,balance FROM users ORDER BY balance DESC,id')]
            state=dict(ranking=ranking,paused=paused_at(db) is not None,closed=bool(db.execute('SELECT closed FROM rounds WHERE id=?',(rid,)).fetchone()[0]),name=u['name'],avatar=u['avatar'],balance=points(db.execute('SELECT balance FROM users WHERE id=?',(u['id'],)).fetchone()[0]),firstRound=db.execute('SELECT first_round FROM pricing').fetchone()[0],rid=rid,start=start,now=time.time(),stake=stake,messages=[dict(m) for m in reversed(messages)],draws=[dict(d) for d in draws],bets=[dict(b) for b in bets])
        self.send_data(200,state)

    def do_POST(self):
        try:
            length=int(self.headers.get('Content-Length',0))
            if not 0<length<=8192 or self.headers.get_content_type()!='application/json':
                return self.send_data(400,{})
            data=json.loads(self.rfile.read(length))
            if not isinstance(data,dict):
                raise ValueError()
        except (TypeError,ValueError):
            return self.send_data(400,{})
        status=200
        result={}
        cookie=None
        with transaction() as db:
            if self.path in ('/api/register','/api/login'):
                name=data.get('name')
                pwd=data.get('password')
                if not isinstance(name,str) or not isinstance(pwd,str) or not 0<len(name.strip())<=16 or not 6<=len(pwd)<=128 or name.strip()=='开奖机器人':
                    return self.send_data(400,{'error':'用户名限 1–16 字，密码限 6–128 字'})
                name=name.strip()
                ip=self.client_address[0]
                now=time.time()
                db.execute('DELETE FROM attempts WHERE started<?',(now-300,))
                db.execute('INSERT OR IGNORE INTO attempts VALUES(?,?,0)',(ip,now))
                if db.execute('SELECT count FROM attempts WHERE ip=?',(ip,)).fetchone()[0]>=30:
                    return self.send_data(429,{'error':'操作频繁，请稍后再试'})
                db.execute('UPDATE attempts SET count=count+1 WHERE ip=?',(ip,))
                u=db.execute('SELECT * FROM users WHERE name=?',(name,)).fetchone()
                if self.path.endswith('register'):
                    if u or name==ADMIN:
                        return self.send_data(409,{'error':'用户名已注册'})
                    salt=secrets.token_bytes(16)
                    avatar=secrets.choice(['🐼','🦊','🐯','🐨','🐸','🐧','🐱','🐶','🐬','🦁','🐰','🐻'])
                    uid=db.execute('INSERT INTO users(name,salt,hash,avatar) VALUES(?,?,?,?)',(name,salt,digest(pwd,salt),avatar)).lastrowid
                elif not u or not hmac.compare_digest(digest(pwd,u['salt']),u['hash']):
                    return self.send_data(401,{'error':'用户名或密码有误'})
                else:
                    uid=u['id']
                cookie=secrets.token_urlsafe(32)
                db.execute('DELETE FROM sessions WHERE expires<=?',(now,))
                db.execute('INSERT INTO sessions VALUES(?,?,?)',(hashlib.sha256(cookie.encode()).hexdigest(),uid,now+86400))
            elif self.path=='/api/logout':
                db.execute('DELETE FROM sessions WHERE token=?',(self.token(),))
                cookie=''
            elif self.path=='/api/chat':
                u=self.user(db)
                if not u:
                    return self.send_data(401,{'error':'请重新登录'})
                t=data.get('text')
                if not isinstance(t,str) or not 0<len(t.strip())<=500:
                    return self.send_data(400,{'error':'消息限 1–500 字'})
                reply=handle_message(db,u,t.strip())
                if reply:
                    db.execute('INSERT INTO pending(body,due) VALUES(?,?)',(u['name']+'：'+reply,time.time()+1+secrets.randbelow(1751)/1000))
            else:
                status=404
        self.send_data(status,result,cookie)

class Server(ThreadingMixIn,HTTPServer):
    daemon_threads=True

def ticker():
    while True:
        with transaction() as db:
            advance(db)
        time.sleep(.15)

if __name__=='__main__':
    initialize()
    threading.Thread(target=ticker,daemon=True).start()
    server=Server(('0.0.0.0',10044),Handler)
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.options |= ssl.OP_NO_TLSv1 | ssl.OP_NO_TLSv1_1
    context.load_cert_chain('/etc/pc28-room/cert.pem','/etc/pc28-room/key.pem')
    server.socket=context.wrap_socket(server.socket,server_side=True)
    server.serve_forever()
