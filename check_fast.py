import app, odds, tempfile
from pathlib import Path
from unittest.mock import patch
with tempfile.TemporaryDirectory() as root, patch.object(app.time,'time',return_value=1000) as clock:
    app.DB=str(Path(root)/'test.sqlite')
    app.initialize()
    with app.transaction() as db:
        db.execute("insert into users(name) values('P'),('wsz1998')")
        p,a=db.execute('select * from users order by id').fetchall()
        send=lambda t: app.handle_message(db,p,t)
        assert '余额 -1120' in send('单1000 大单20，100押3')
        assert '当前积分 -1120'==send('查分300')
        for t in ('9押3','10押28','小60001','小单30001','豹子10001','对子9','10押27 错误'):
            assert '未受理' in send(t)
        assert '仅管理员' in send('关闭开奖')
        clock.return_value=1029
        app.handle_message(db,a,'关闭开奖')
        clock.return_value=1900
        assert '暂停' in send('大10')
        app.initialize() if False else None
        app.handle_message(db,a,'开启开奖')
        clock.return_value=1901
        assert '封盘' in send('大10')
        assert any('共 1120' in r[0] for r in db.execute('select body from messages'))
        clock.return_value=1911
        with patch.object(app.secrets,'randbelow',side_effect=[0,1,2]):
            app.advance(db)
        assert db.execute('select balance from users where id=1').fetchone()[0]==(2000+10500-1120)*10
        assert odds.rate('小单')==46 and odds.rate('大单')==42 and odds.rate('对子')==34
        assert len(odds.SUM_ODDS)==28
        assert '小单' in odds.winning_tags([3,5,5]) and '大双' in odds.winning_tags([4,5,5])
        assert sorted((r[0] for r in db.execute('select paid10 from bets')))==[0,20000,105000]
print('PASS negative balance, limits, atomic parsing, paused clock, authorization, freeze, payout and 13/14')
